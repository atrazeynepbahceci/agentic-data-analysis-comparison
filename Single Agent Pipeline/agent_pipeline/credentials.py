"""BigQuery credentials from the environment, as an alternative to a key file path in GOOGLE_APPLICATION_CREDENTIALS:
either one GOOGLE_SA_<FIELD> setting per field of the service-account key (e.g. in .env; GOOGLE_SA_PRIVATE_KEY keeps
its line breaks as literal \\n), or the whole key JSON on one line in GOOGLE_CREDENTIALS_JSON. The fields win."""
from __future__ import annotations

import json
from collections.abc import Mapping

from agent_pipeline.errors import ConfigError

ENV_VAR = "GOOGLE_CREDENTIALS_JSON"
FIELD_PREFIX = "GOOGLE_SA_"
FIELDS = (
    "type", "project_id", "private_key_id", "private_key", "client_email", "client_id", "auth_uri", "token_uri",
    "auth_provider_x509_cert_url", "client_x509_cert_url", "universe_domain",
)
REQUIRED = ("type", "private_key", "client_email", "token_uri")


def _from_fields(env: Mapping[str, str]) -> dict | None:
    values = {f: (env.get(FIELD_PREFIX + f.upper()) or "").strip() for f in FIELDS}
    if not any(values.values()):
        return None
    missing = sorted(FIELD_PREFIX + f.upper() for f in REQUIRED if not values[f])
    if missing:
        raise ConfigError("missing service-account key field(s): " + ", ".join(missing))
    values["private_key"] = values["private_key"].replace("\\n", "\n")
    return {k: v for k, v in values.items() if v}


def load_credentials(env: Mapping[str, str]):
    """Service-account credentials from *env*, or None when neither the GOOGLE_SA_* fields nor GOOGLE_CREDENTIALS_JSON
    are set.
    Errors never include the key itself."""
    fields = _from_fields(env)
    if fields is not None:
        return _credentials(fields, f"the {FIELD_PREFIX}* fields")
    raw = (env.get(ENV_VAR) or "").strip()
    if not raw:
        return None
    try:
        info = json.loads(raw)
    except ValueError as e:
        raise ConfigError(
            f"{ENV_VAR} is not valid JSON (line {e.lineno}, column {e.colno}); put the whole key on one line, "
            "in single quotes"
        ) from None
    if not isinstance(info, dict):
        raise ConfigError(f"{ENV_VAR} must be a service-account key (a JSON object)")
    return _credentials(info, ENV_VAR)


def _credentials(info: dict, source: str):
    from google.oauth2 import service_account

    try:
        return service_account.Credentials.from_service_account_info(info)
    except (ValueError, KeyError, TypeError) as e:
        raise ConfigError(f"{source}: not a usable service-account key ({type(e).__name__})") from None
