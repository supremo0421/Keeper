"""Native folder picker isolated from Flask worker threads."""
import sys
from pathlib import Path


def pick_folder(initial):
    import tkinter as tk
    from tkinter import filedialog
    window = tk.Tk()
    window.withdraw()
    window.attributes("-topmost", True)
    try:
        return filedialog.askdirectory(parent=window, title="Keeper · 폴더 선택",
                                       initialdir=initial if Path(initial).is_dir() else None,
                                       mustexist=True)
    finally:
        window.destroy()


if __name__ == "__main__":
    print(pick_folder(sys.argv[1] if len(sys.argv) > 1 else ""))
