# SPDX-FileCopyrightText: 2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""ORCHA client."""

import requests


def bearer_headers(token):
    """Authorization headers for a token, or none when ORCHA has auth off."""
    return {"Authorization": f"Bearer {token}"} if token else {}


class OrchaClient:
    """ORCHA client."""

    def __init__(
        self,
        key_path=None,
        key_id=None,
        tenant=None,
        base_url=None,
        public_url=None,
        ssl_verify=True,
    ):
        """Constructor."""
        self.key_path = key_path
        self.key_id = key_id
        self.tenant = tenant
        self.base_url = base_url
        self.public_url = public_url or base_url
        self.ssl_verify = ssl_verify
        self._private_key = None

    @property
    def private_key(self):
        """Retrieve the private key needed to connect to ORCHA."""
        if self._private_key is None:
            if not self.key_path:
                raise RuntimeError("No private key configured for ORCHA client.")
            try:
                with open(self.key_path) as f:
                    self._private_key = f.read()
            except FileNotFoundError:
                raise RuntimeError(f"Private key file not found: {self.key_path}")
            except PermissionError:
                raise RuntimeError(
                    f"Permission denied reading private key: {self.key_path}"
                )
        return self._private_key

    def trigger_workflow(self, payload, token):
        """Trigger an ORCHA workflow."""
        response = requests.post(
            f"{self.base_url}/workflows/",
            json=payload,
            headers=bearer_headers(token),
            timeout=10,
            verify=self.ssl_verify,
        )
        response.raise_for_status()
        return response.json()

    def get_workflow(self, workflow_id, token):
        """Get the status and result of an ORCHA workflow."""
        response = requests.get(
            f"{self.base_url}/workflows/{workflow_id}",
            headers=bearer_headers(token),
            timeout=10,
            verify=self.ssl_verify,
        )
        response.raise_for_status()
        return response.json()

    def stream_url(self, workflow_id: str, token=None):
        """Create the stream URL for an ORCHA workflow."""
        url = f"{self.public_url}/workflows/{workflow_id}/stream"
        return f"{url}?token={token}" if token else url
