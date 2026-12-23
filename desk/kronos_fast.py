"""The same sampling loop as Kronos's own `auto_regressive_inference`, with a
key/value cache.

Kronos's loop runs the whole transformer over the full window (400+ candles)
for every path at every step.  All paths share the same history, and causal
attention never changes what an earlier position computed, so:

  * the history is run through the model once, for one copy, and its
    attention keys/values are kept;
  * each new candle is then one token per path, attending to the kept keys.

The numbers are the model's own: `self_check` compares the logits from this
loop with the ones Kronos's `decode_s1` / `decode_s2` produce for the same
tokens, and the worker falls back to Kronos's unmodified `predict_batch`
whenever that check does not pass.  Nothing in vendor/Kronos is changed.
"""

from __future__ import annotations

import math

import torch
import torch.nn.functional as F


def _heads(x: torch.Tensor, n_heads: int) -> torch.Tensor:
    """[B, T, d] -> [B, heads, T, d / heads]"""
    b, t, d = x.shape
    return x.view(b, t, n_heads, d // n_heads).transpose(1, 2)


def _rotate(t: torch.Tensor, pos: int, inv_freq: torch.Tensor) -> torch.Tensor:
    """What RotaryPositionalEmbedding does to the vector at absolute position `pos`."""
    freqs = float(pos) * inv_freq
    emb = torch.cat((freqs, freqs), dim=-1)
    x1, x2 = t.chunk(2, dim=-1)
    return t * emb.cos() + torch.cat((-x2, x1), dim=-1) * emb.sin()


def _attend(q, k_shared, v_shared, k_own, v_own):
    """q [B,H,1,hd] over the shared history [1,H,L,hd] plus each path's own tokens [B,H,G,hd]."""
    scale = 1.0 / math.sqrt(q.size(-1))
    s_shared = torch.matmul(q, k_shared.transpose(-1, -2))
    if k_own is None:
        return torch.matmul(torch.softmax(s_shared * scale, dim=-1), v_shared)
    s_own = torch.matmul(q, k_own.transpose(-1, -2))
    w = torch.softmax(torch.cat((s_shared, s_own), dim=-1) * scale, dim=-1)
    n = s_shared.size(-1)
    return torch.matmul(w[..., :n], v_shared) + torch.matmul(w[..., n:], v_own)


@torch.no_grad()
def sample_paths(model, tokenizer, x, x_stamp, y_stamp, n_paths: int, pred_len: int,
                 clip: float = 5, T: float = 1.0, top_k: int = 0, top_p: float = 0.9, record=None):
    """x [1,L,6] (normalised), x_stamp [1,L,5], y_stamp [1,P,5].

    Returns the decoded forecast [n_paths, P, 6] in normalised units and the
    sampled token ids.  `record`, if a list, receives the raw logits of every
    step (used by self_check).
    """
    from model.kronos import sample_from_logits  # Kronos's own sampler

    x = torch.clip(x, -clip, clip)
    s1, s2 = tokenizer.encode(x, half=True)                  # [1, L] each
    L, B = s1.size(1), n_paths

    # ---- the shared history, once ------------------------------------------
    h = model.token_drop(model.embedding([s1, s2]) + model.time_emb(x_stamp))
    shared = []
    for layer in model.transformer:
        a = layer.self_attn
        xn = layer.norm1(h)
        q, k, v = (_heads(p(xn), a.n_heads) for p in (a.q_proj, a.k_proj, a.v_proj))
        q, k = a.rotary(q, k)
        att = F.scaled_dot_product_attention(q, k, v, is_causal=True)
        h = h + a.out_proj(att.transpose(1, 2).contiguous().view(1, L, a.d_model))
        h = h + layer.ffn(layer.norm2(h))
        shared.append((k, v))
    ctx = model.norm(h)                                       # [1, L, d]
    ca = model.dep_layer.cross_attn
    kc_shared, vc_shared = _heads(ca.k_proj(ctx), ca.n_heads), _heads(ca.v_proj(ctx), ca.n_heads)
    ctx_last = ctx[:, -1:, :].expand(B, 1, -1)
    s1_logits = model.head(ctx[:, -1, :]).expand(B, -1)

    own = [(None, None) for _ in model.transformer]
    kc_own = vc_own = None
    gen_pre = s1.new_empty(B, pred_len)
    gen_post = s2.new_empty(B, pred_len)

    for i in range(pred_len):
        if record is not None:
            record.append({"s1_logits": s1_logits.clone()})
        sample_pre = sample_from_logits(s1_logits.clone(), temperature=T, top_k=top_k, top_p=top_p,
                                        sample_logits=True)       # [B, 1]

        # second half of the token, conditioned on the first (Kronos's decode_s2).
        # Its rotation uses position 0 for a one-token query, which is the identity.
        q2 = _heads(ca.q_proj(model.embedding.emb_s1(sample_pre)), ca.n_heads)
        att2 = _attend(q2, kc_shared, vc_shared, kc_own, vc_own)
        att2 = ca.out_proj(att2.transpose(1, 2).contiguous().view(B, 1, ca.d_model))
        s2_logits = model.head.cond_forward(model.dep_layer.norm(ctx_last + att2))[:, -1, :]
        if record is not None:
            record[-1]["s2_logits"] = s2_logits.clone()
        sample_post = sample_from_logits(s2_logits.clone(), temperature=T, top_k=top_k, top_p=top_p,
                                         sample_logits=True)

        gen_pre[:, i] = sample_pre.squeeze(-1)
        gen_post[:, i] = sample_post.squeeze(-1)
        if i == pred_len - 1:
            break

        # ---- one new token per path through the cached model ---------------
        pos = L + i
        h = model.embedding([sample_pre, sample_post]) + model.time_emb(y_stamp[:, i:i + 1, :].expand(B, 1, -1))
        for li, layer in enumerate(model.transformer):
            a = layer.self_attn
            xn = layer.norm1(h)
            q, k, v = (_heads(p(xn), a.n_heads) for p in (a.q_proj, a.k_proj, a.v_proj))
            q, k = _rotate(q, pos, a.rotary.inv_freq), _rotate(k, pos, a.rotary.inv_freq)
            k_own, v_own = own[li]
            k_own = k if k_own is None else torch.cat((k_own, k), dim=2)
            v_own = v if v_own is None else torch.cat((v_own, v), dim=2)
            own[li] = (k_own, v_own)
            att = _attend(q, shared[li][0], shared[li][1], k_own, v_own)
            h = h + a.out_proj(att.transpose(1, 2).contiguous().view(B, 1, a.d_model))
            h = h + layer.ffn(layer.norm2(h))
        c = model.norm(h)                                     # [B, 1, d]
        ctx_last = c
        kc, vc = _heads(ca.k_proj(c), ca.n_heads), _heads(ca.v_proj(c), ca.n_heads)
        kc_own = kc if kc_own is None else torch.cat((kc_own, kc), dim=2)
        vc_own = vc if vc_own is None else torch.cat((vc_own, vc), dim=2)
        s1_logits = model.head(c[:, -1, :])

    full_pre = torch.cat([s1.expand(B, -1), gen_pre], dim=1)
    full_post = torch.cat([s2.expand(B, -1), gen_post], dim=1)
    z = tokenizer.decode([full_pre, full_post], half=True)   # [B, L + P, 6]
    return z[:, -pred_len:, :], (s1, s2, gen_pre, gen_post)


@torch.no_grad()
def self_check(model, tokenizer, x, x_stamp, y_stamp, paths: int = 3, steps: int = 4,
               tolerance: float = 2e-3) -> tuple[bool, float]:
    """Compare this loop's logits with Kronos's own decode_s1 / decode_s2 on the same tokens."""
    record: list = []
    _z, (s1, s2, gen_pre, gen_post) = sample_paths(model, tokenizer, x, x_stamp, y_stamp, paths, steps,
                                                   record=record)
    worst = 0.0
    for i in range(steps):
        pre = torch.cat([s1.expand(paths, -1), gen_pre[:, :i]], dim=1)
        post = torch.cat([s2.expand(paths, -1), gen_post[:, :i]], dim=1)
        stamp = torch.cat([x_stamp, y_stamp[:, :i, :]], dim=1).expand(paths, -1, -1)
        ref_s1, ref_ctx = model.decode_s1(pre, post, stamp)
        ref_s2 = model.decode_s2(ref_ctx, gen_pre[:, i:i + 1])
        worst = max(worst,
                    float((ref_s1[:, -1, :] - record[i]["s1_logits"]).abs().max()),
                    float((ref_s2[:, -1, :] - record[i]["s2_logits"]).abs().max()))
    return worst <= tolerance, worst
