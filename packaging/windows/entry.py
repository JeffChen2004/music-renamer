"""Packaging entry only; all GUI and command-line behavior remains in app.main."""
from music_renamer_gui.app import main

if __name__ == "__main__":
    raise SystemExit(main())
