"""No console or log files. Never show the per-session URL in an error."""
import asyncio
import ctypes
import os
from pathlib import Path


def main():
    os.chdir(Path(__file__).resolve().parent)
    import jarvis
    asyncio.run(jarvis.main())


if __name__ == "__main__":
    try:
        main()
    except (Exception, SystemExit):
        it = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 1023 == 16
        error = ("Impossibile avviare Jarvis. Controlla il browser predefinito o reinstalla l'app."
                 if it else "Jarvis could not start. Check your default browser or reinstall the app.")
        ctypes.windll.user32.MessageBoxW(None, error, "Jarvis Desktop", 0x10)
