import os
from urllib.parse import urlsplit

import requests
from dotenv import load_dotenv


class ClienteGanado:
    def __init__(self, url=None, token=None):
        load_dotenv()
        self.url = (
            url or os.environ.get("GANADO_API_URL", "http://127.0.0.1:5000")
        ).rstrip("/")

        parsed = urlsplit(self.url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise ValueError("GANADO_API_URL debe ser la dirección base de la app.")

        if parsed.scheme != "https" and parsed.hostname not in {
            "127.0.0.1", "localhost", "::1"
        }:
            raise ValueError("Usa HTTPS para enviar la clave a un servicio remoto.")

        token = token or os.environ.get("GANADO_API_TOKEN", "")
        if not 32 <= len(token) <= 128 or not all(
            c.isalnum() or c in "_-" for c in token
        ):
            raise ValueError(
                "Configura GANADO_API_TOKEN con la clave que generaste en Mi cuenta."
            )

        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        })

    def request(self, method, path, **kwargs):
        if not path.startswith("/api/") or any(x in path for x in ("..", "?", "#")):
            raise ValueError("Ruta de API inválida.")

        response = self.session.request(
            method, self.url + path, timeout=(8, 25),
            allow_redirects=False, **kwargs
        )

        if response.status_code == 401:
            raise RuntimeError("Clave inválida o desactivada. Genera una nueva en Mi cuenta.")

        if not 200 <= response.status_code < 300:
            try:
                detail = response.json().get("error", "No se pudo completar la solicitud.")
            except (ValueError, AttributeError):
                detail = "No se pudo completar la solicitud."
            raise RuntimeError(f"HTTP {response.status_code}: {detail}")

        return response.json()

    def vacas_activas(self):
        return [
            vaca for vaca in self.request("GET", "/api/vacas")
            if vaca.get("estado", "activa") == "activa" and vaca.get("collar_id")
        ]

    def ranchos(self):
        return self.request("GET", "/api/ranchos")

    def enviar_medicion(self, medicion):
        return self.request("POST", "/api/mediciones", json=medicion)