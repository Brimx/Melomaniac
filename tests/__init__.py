import os

# Las pruebas comprueban textos en español. Sin fijarlo, en un sistema en inglés
# (la CI) la app usa inglés y fallan. Los subprocesos heredan la variable.
os.environ["LANGUAGE"] = "es"
