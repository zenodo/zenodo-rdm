# SPDX-FileCopyrightText: 2023-2026 CERN
# SPDX-License-Identifier: GPL-3.0-or-later
"""Zenodo files utilities."""

import mimetypes
import threading
import time
import unicodedata
from io import BytesIO
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

import requests
from flask import current_app, make_response, redirect, request
from invenio_db import db
from invenio_files_rest.helpers import sanitize_mimetype, send_stream
from invenio_files_rest.storage.pyfs import pyfs_storage_factory
from werkzeug.http import dump_options_header

try:
    from invenio_xrootd.storage import EOSFileStorage as BaseFileStorage
    from requests_kerberos import DISABLED, HTTPKerberosAuth
except ImportError:
    # fake requests_kerberos
    HTTPKerberosAuth = type("obj", (object,), {})
    DISABLED = 3
    # use base PyFSFileStorage instead
    from invenio_files_rest.storage.pyfs import PyFSFileStorage as BaseFileStorage

_eos_sessions = threading.local()


class EOSFilesOffload(BaseFileStorage):
    """Offload file downloads to another server."""

    def _get_auth_session(self):
        """Get this thread's requests session with authentication configured.

        If X.509 is enabled, it will be used, otherwise kerberos will be used.
        """
        # Reused so each download doesn't pay a new TLS handshake with EOS. One per
        # thread, since requests doesn't promise a Session is thread-safe
        s = getattr(_eos_sessions, "session", None)
        if s is not None:
            return s
        s = _eos_sessions.session = requests.Session()
        x509_enabled = current_app.config.get("ZENODO_EOS_OFFLOAD_AUTH_X509", False)
        cert = current_app.config.get("ZENODO_EOS_OFFLOAD_X509_CERT_PATH")
        key = current_app.config.get("ZENODO_EOS_OFFLOAD_X509_KEY_PATH")
        if x509_enabled and cert and key:
            s.cert = (cert, key)
            s.verify = False
        else:
            # Default to kerberos
            s.auth = HTTPKerberosAuth(DISABLED)
            s.verify = False
        return s

    def _get_eos_redirect_path(self):
        """Get the real path of the file streamed from another server."""
        host = current_app.config["ZENODO_EOS_OFFLOAD_HTTPHOST"]
        redirect_base_path = current_app.config["ZENODO_EOS_OFFLOAD_REDIRECT_BASE_PATH"]
        base_path = urlsplit(self.fileurl).path
        session = self._get_auth_session()
        eos_resp = session.get(
            f"{host}/{base_path}",
            allow_redirects=False,
            timeout=5,
        )
        if eos_resp.status_code != 307:
            raise Exception(
                f"EOS redirect failed "
                f"with response code:{eos_resp.status_code} "
                f" and error: {eos_resp.text}"
            )

        eos_url = eos_resp.next.url
        eos_url_parts = urlsplit(eos_url)
        redirect_path = f"{redirect_base_path}/{eos_url_parts.scheme}/{eos_url_parts.hostname}/{eos_url_parts.port}/{eos_url_parts.path}"
        return urlunsplit(("", "", redirect_path, eos_url_parts.query, ""))

    def send_file(
        self,
        filename,
        mimetype=None,
        restricted=True,
        checksum=None,
        trusted=False,
        chunk_size=None,
        as_attachment=False,
        **kwargs,
    ):
        """Send file."""
        if request.method == "HEAD":
            # Size, checksum and mtime come from the database. Opening the file
            # on EOS only to drop the body holds the request's transaction open
            # for the whole XRootD round trip.
            md5 = (
                checksum.split(":", 1)[1]
                if checksum and checksum.startswith("md5:")
                else None
            )
            return send_stream(
                BytesIO(),
                filename,
                self._size,
                self._modified,
                mimetype=mimetype,
                restricted=restricted,
                etag=checksum,
                content_md5=md5,
                chunk_size=chunk_size,
                trusted=trusted,
                as_attachment=as_attachment,
            )

        # The permission checks are done. End the transaction so pgbouncer gets its
        # server connection back before calling EOS, which can take seconds, or
        # streaming the whole file through this worker. A download writes nothing,
        # and the session is rolled back at the end of the request anyway.
        # rollback() rather than close(), so objects already loaded, like
        # current_user, stay attached for code that runs later in the request.
        session = db.session()
        if not session.in_nested_transaction():
            session.rollback()

        should_offload = (
            current_app.config["ZENODO_EOS_OFFLOAD_ENABLED"]
            and current_app.config["FILES_REST_XSENDFILE_ENABLED"]
        )

        if should_offload:
            response = make_response()

            try:
                response.headers["X-Accel-Redirect"] = self._get_eos_redirect_path()
            except Exception as ex:
                current_app.logger.exception(ex)
                # fallback to normal file download
                return super().send_file(
                    filename,
                    mimetype=mimetype,
                    restricted=restricted,
                    checksum=checksum,
                    trusted=trusted,
                    chunk_size=chunk_size,
                    as_attachment=as_attachment,
                    **kwargs,
                )

            response.headers["X-Accel-Buffering"] = "yes"
            response.headers["X-Accel-Limit-Rate"] = "off"

            mimetype = mimetypes.guess_type(filename)[0]
            if mimetype is not None:
                mimetype = sanitize_mimetype(mimetype, filename=filename)

            if mimetype is None:
                mimetype = "application/octet-stream"

            response.mimetype = mimetype

            # Force Content-Disposition for application/octet-stream to prevent
            # Content-Type sniffing.
            # (from invenio-files-rest)
            if as_attachment or mimetype == "application/octet-stream":
                # see https://github.com/pallets/werkzeug/blob/main/src/werkzeug/utils.py#L456-L465
                try:
                    filename.encode("ascii")
                except UnicodeEncodeError:
                    simple = unicodedata.normalize("NFKD", filename)
                    simple = simple.encode("ascii", "ignore").decode("ascii")
                    # safe = RFC 5987 attr-char
                    quoted = quote(filename, safe="!#$&+-.^_`|~")
                    filenames = {"filename": simple, "filename*": f"UTF-8''{quoted}"}
                else:
                    filenames = {"filename": filename}
                response.headers.set("Content-Disposition", "attachment", **filenames)
            else:
                response.headers.set("Content-Disposition", "inline")

            # Security-related headers for the download (from invenio-files-rest)
            response.headers["Content-Security-Policy"] = "default-src 'none';"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Download-Options"] = "noopen"
            response.headers["X-Permitted-Cross-Domain-Policies"] = "none"
            response.headers["X-Frame-Options"] = "deny"
            response.headers["X-XSS-Protection"] = "1; mode=block"
            return response
        else:
            return super().send_file(
                filename,
                mimetype=mimetype,
                restricted=restricted,
                checksum=checksum,
                trusted=trusted,
                chunk_size=chunk_size,
                as_attachment=as_attachment,
                **kwargs,
            )


class EOSGatewayError(Exception):
    """Getting a download URL from the EOS HTTP gateway failed."""


class EOSGatewayOffload(EOSFilesOffload):
    """Redirect file downloads to the EOS HTTP gateway, with a read-only token."""

    def _get_gateway_url(self, mimetype, disposition):
        """Get the file's URL on the gateway, with a fresh token."""
        config = current_app.config
        gateway = config["ZENODO_EOS_GATEWAY_URL"].rstrip("/")
        if not gateway:
            raise EOSGatewayError("ZENODO_EOS_GATEWAY_URL is not set")
        eos_path = "/" + urlsplit(self.fileurl).path.lstrip("/")
        root = config["ZENODO_EOS_GATEWAY_ROOT_PATH"].rstrip("/")
        if not eos_path.startswith(f"{root}/"):
            raise EOSGatewayError(
                f"EOS path {eos_path} is outside the gateway root {root}"
            )

        expires = int(time.time()) + config["ZENODO_EOS_GATEWAY_TOKEN_TTL"]
        session = self._get_auth_session()
        eos_resp = session.post(
            f"{config['ZENODO_EOS_OFFLOAD_HTTPHOST']}/v1/eos/rest/gateway/token_cmd",
            json={
                "path": eos_path,
                # EOS refuses "rx" tokens for files with "no permission!"
                "permission": "r",
                "expires": str(expires),
                "allowtree": False,
            },
            timeout=5,
        )
        body = eos_resp.json() if eos_resp.ok else {}
        token = body.get("stdOut", "").strip()
        if body.get("retc") != "0" or not token.startswith("zteos64:"):
            raise EOSGatewayError(
                f"EOS token request failed "
                f"with response code:{eos_resp.status_code} "
                f" and error: {body.get('stdErr') or eos_resp.text}"
            )

        # The gateway sends these back as Content-Type and Content-Disposition.
        # The gateway also sanitizes them, e.g. "text/html" is served as "text/plain",
        # so even if a client overrides them there is no danger of abuse.
        query = urlencode(
            {
                "response-content-type": mimetype,
                "response-content-disposition": disposition,
            },
            quote_via=quote,
        )
        return f"{gateway}{eos_path[len(root) :]}?{query}&{token}"

    def send_file(
        self,
        filename,
        mimetype=None,
        restricted=True,
        checksum=None,
        trusted=False,
        chunk_size=None,
        as_attachment=False,
        **kwargs,
    ):
        """Send file."""
        send_kwargs = dict(
            mimetype=mimetype,
            restricted=restricted,
            checksum=checksum,
            trusted=trusted,
            chunk_size=chunk_size,
            as_attachment=as_attachment,
            **kwargs,
        )
        # No need to redirect HEAD requests to the gateway
        if request.method == "HEAD":
            return super().send_file(filename, **send_kwargs)

        # End the transaction before the token request, see EOSFilesOffload
        session = db.session()
        if not session.in_nested_transaction():
            session.rollback()

        mimetype = mimetypes.guess_type(filename)[0]
        if mimetype is not None:
            mimetype = sanitize_mimetype(mimetype, filename=filename)

        if mimetype is None:
            mimetype = "application/octet-stream"

        # Force Content-Disposition for application/octet-stream to prevent
        # Content-Type sniffing (from invenio-files-rest). The gateway URL ends
        # in ".../data", so inline needs the filename too, or browsers save the
        # file as "data".
        attachment = as_attachment or mimetype == "application/octet-stream"
        disposition = dump_options_header(
            "attachment" if attachment else "inline",
            _filename_options(filename),
        )

        try:
            url = self._get_gateway_url(mimetype, disposition)
        except Exception as ex:
            current_app.logger.exception(ex)
            # fallback to the X-Accel-Redirect offload, or a normal download
            return super().send_file(filename, **send_kwargs)

        response = redirect(url)
        # The URL carries a token, keep it out of caches
        response.headers["Cache-Control"] = "no-store"
        return response


def _filename_options(filename):
    """Content-Disposition filename options, RFC 5987 encoded for non-ASCII names."""
    # see https://github.com/pallets/werkzeug/blob/main/src/werkzeug/utils.py#L456-L465
    try:
        filename.encode("ascii")
    except UnicodeEncodeError:
        simple = unicodedata.normalize("NFKD", filename)
        simple = simple.encode("ascii", "ignore").decode("ascii")
        # safe = RFC 5987 attr-char
        quoted = quote(filename, safe="!#$&+-.^_`|~")
        return {"filename": simple, "filename*": f"UTF-8''{quoted}"}
    return {"filename": filename}


def storage_factory(**kwargs):
    """Create custom storage factory to enable file offloading."""
    return pyfs_storage_factory(filestorage_class=EOSFilesOffload, **kwargs)


def gateway_storage_factory(**kwargs):
    """Create storage factory that redirects downloads to the EOS HTTP gateway."""
    return pyfs_storage_factory(filestorage_class=EOSGatewayOffload, **kwargs)
