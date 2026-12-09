import os
import tempfile
import unittest
from unittest.mock import patch

from services.mobile.auth_webview import tls_ca_diagnostic


class MobileTlsDiagnosticTests(unittest.TestCase):
    def test_reports_ca_state_without_exposing_paths(self):
        with tempfile.NamedTemporaryFile() as bundle:
            with patch.dict(os.environ, {
                "REQUESTS_CA_BUNDLE": "/private/secret-value/missing.pem",
                "CURL_CA_BUNDLE": bundle.name,
                "SSL_CERT_FILE": "",
            }), patch("certifi.where", return_value=bundle.name):
                result = tls_ca_diagnostic()
        self.assertIn("certifi=válido", result)
        self.assertIn("REQUESTS_CA_BUNDLE=no encontrado", result)
        self.assertIn("CURL_CA_BUNDLE=válido", result)
        self.assertIn("SSL_CERT_FILE=sin definir", result)
        self.assertNotIn("secret-value", result)
        self.assertNotIn(bundle.name, result)

    def test_certifi_failure_is_reported_without_exception_details(self):
        with patch("certifi.where", side_effect=RuntimeError("private-secret")):
            result = tls_ca_diagnostic()
        self.assertIn("certifi=no disponible", result)
        self.assertNotIn("private-secret", result)
