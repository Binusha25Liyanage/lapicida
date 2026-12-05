"""Run once (or after moving the project folder) to (re)create the desktop + Start Menu shortcuts."""
from core import shell

if __name__ == "__main__":
    shell.ensure_icon()
    for p in shell.create_shortcuts():
        print("Created:", p)
    print("To pin to the taskbar: right-click the desktop icon → Show more options → Pin to taskbar.")
