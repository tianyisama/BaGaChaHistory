import os
from pathlib import Path
import sys

RESOURCE_ROOT = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
APP_ROOT = Path(os.environ.get('BA_GACHA_HOME') or
                (Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False)
                 else Path(__file__).resolve().parent))
