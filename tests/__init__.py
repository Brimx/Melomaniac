import atexit
import os
import shutil
import tempfile

# Las pruebas comprueban textos en español. Sin fijarlo, en un sistema en inglés
# (la CI) la app usa inglés y fallan. Los subprocesos heredan la variable.
os.environ["LANGUAGE"] = "es"

# La suite nunca escribe en la config/ real: ajustes, historial y cachés van a un
# temporal. Debe fijarse antes de importar services.authentication.
_CONFIG = tempfile.mkdtemp(prefix="melomaniac-tests-")
os.environ["MELOMANIAC_CONFIG_DIR"] = _CONFIG
atexit.register(shutil.rmtree, _CONFIG, ignore_errors=True)
