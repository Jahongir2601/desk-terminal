"""Entry point.

    python app.py                        # in your terminal
    textual serve "python app.py"        # in your browser, http://localhost:8000
"""

from desk.ui import DeskApp

if __name__ == "__main__":
    DeskApp().run()
