# Candidatos Android

Usar el entorno de desarrollo de `requirements.txt`, Python 3.14, Java 17, Flutter y los SDK/NDK indicados en `.github/workflows/build-binaries.yml`. El comando de entrada prepara un proyecto temporal y el wheel Android de SpotAPI con hash de origen fijo. La referencia local de `pyproject.toml` se resuelve dentro de ese entorno temporal. Ejecutar desde el checkout Git.

```powershell
python scripts/build_android.py --version 5.15.1 --arch arm64-v8a --output build/apk/Melomaniac-test.apk
python scripts/run_android_avd.py --arch x86_64
```

El primer comando produce una instalación de prueba independiente `com.brimx.melomaniac.test`. El segundo usa el emulador. Mantener un solo dispositivo de prueba conectado. Para probar una actualización sobre la instalación estable hace falta el mismo certificado y un código superior. No desinstalar para sortear un conflicto de firma.

CI serializa el trabajo Android y calcula el código en segundos desde 2020 UTC. El reloj del runner debe ser fiable. Configurar `ANDROID_VERSION_CODE_FLOOR` con el máximo ya distribuido y actualizarlo tras distribuir candidatos. Para obtener un candidato estable se requieren la huella pública `ANDROID_CERT_SHA256` y la configuración de firma del runner. La herramienta comprueba identidad, certificado, código, alineación ZIP y ELF y paquetes internos. Un fallo de comprobación bloquea el artefacto.

Guardar el informe `android-candidate.json` separado del feed de actualización. Completar los campos de dispositivo con modelo, API, resultado por flujo y evidencia sin identificadores privados. No registrar cookies, cabeceras, rutas personales ni URLs firmadas.

1. Probar instalación y actualización conservando sesión, configuración y trabajos. Comprobar Spotify, Apple Music y YouTube Music tras reiniciar y después de perder red.
2. Ejecutar el [ensayo de audio](comparacion-motores-audio.md) con batería normal y restringida. Probar A24 y AVD con páginas de 4 y 16 KiB.
3. Interrumpir descarga en progreso y durante publicación. Verificar que el archivo final sea único, reproducible y no sobrescriba otro archivo. Probar almacenamiento lleno y permisos denegados.
4. Interrumpir transferencia antes del envío, con ID remoto y sin ID tras una respuesta perdida. Verificar orden y repeticiones deliberadas. Si hay diferencias, revisar el destino sin repetir el envío ni borrar el origen.
5. Confirmar el resultado en los tres proveedores y registrar las limitaciones de ejecución en segundo plano. Una marca pendiente impide considerar validado ese flujo.
