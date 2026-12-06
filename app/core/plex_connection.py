import re
import time
from typing import Any, List

from plexapi.exceptions import BadRequest
from plexapi.server import PlexServer

from logging_utils import get_logger
from core.plex_rate_limit import install_plex_rate_limit, wait_for_plex_slot
from core.http_security import plex_server_http_session

log = get_logger("plex_connection")


def row_get(row: Any, key: str, default: Any = None) -> Any:
	try:
		if isinstance(row, dict):
			return row.get(key, default)
		return row[key]
	except Exception:
		return default


def normalize_plex_url(value: Any) -> str:
	url = str(value or "").strip().rstrip("/")

	if url.lower() in ("", "none", "null"):
		return ""

	if not url.startswith(("http://", "https://")):
		url = "http://" + url

	return url


def plex_candidate_base_urls(server_row: Any) -> List[str]:
	urls = []

	for key in ("url", "local_url", "public_url"):
		url = normalize_plex_url(row_get(server_row, key))
		if url and url not in urls:
			urls.append(url)

	return urls


def get_plex_token(server_row: Any) -> str:
	return str(row_get(server_row, "token") or "").strip()


PLEX_TRANSIENT_STATUSES = frozenset({502, 503, 504})
_PLEXAPI_STATUS = re.compile(r"\((\d{3})\) ")


def plex_http_status(exc: Any) -> int | None:
	"""HTTP status of a requests or plexapi error, never its message.

	plexapi raises BadRequest for every status except 401/404 and only keeps
	the code at the start of its message: "(503) service_unavailable; ...".
	"""
	status = getattr(getattr(exc, "response", None), "status_code", None)
	if isinstance(status, int):
		return status
	if isinstance(exc, BadRequest):
		match = _PLEXAPI_STATUS.match(str(exc))
		if match:
			return int(match.group(1))
	return None


def find_working_plex_base_url(
	server_row: Any,
	endpoint: str = "/identity",
	accept: str = "application/xml",
	timeout: int = 15,
) -> str:
	token = get_plex_token(server_row)
	server_id = row_get(server_row, "id", "?")
	server_name = row_get(server_row, "name", "?")

	urls = plex_candidate_base_urls(server_row)

	if not urls:
		return ""

	if not token:
		return urls[0]

	for base_url in urls:
		try:
			wait_for_plex_slot(base_url)

			resp = plex_server_http_session(server_row, retry_reads=True).get(
				f"{base_url}{endpoint}",
				headers={
					"X-Plex-Token": token,
					"Accept": accept,
				},
				timeout=timeout,
			)

			if resp.status_code == 200:
				log.info(
					f"[PLEX URL] Working URL selected "
					f"server_id={server_id} name={server_name} "
					f"endpoint={endpoint} base_url={base_url}"
				)
				return base_url

			log.warning(
				f"[PLEX URL] URL failed "
				f"server_id={server_id} name={server_name} "
				f"endpoint={endpoint} base_url={base_url} HTTP={resp.status_code}"
			)

		except Exception as e:
			log.warning(
				f"[PLEX URL] URL unreachable "
				f"server_id={server_id} name={server_name} "
				f"endpoint={endpoint} base_url={base_url}: {e}"
			)

	return urls[0]


def get_plex_server(
	server_row: Any,
	endpoint: str = "/identity",
	accept: str = "application/xml",
	timeout: int = 20,
):
	base_url = find_working_plex_base_url(
		server_row,
		endpoint=endpoint,
		accept=accept,
		timeout=timeout,
	)
	token = get_plex_token(server_row)

	if not base_url or not token:
		name = row_get(server_row, "name", "?")
		raise RuntimeError(f"Incomplete Plex server configuration (URL/token): {name}")

	session = plex_server_http_session(server_row)
	install_plex_rate_limit(session, base_url)

	# The initial GET / is read-only: retry a busy or restarting Plex briefly.
	attempts = 3
	for attempt in range(attempts):
		try:
			return PlexServer(base_url, token, session=session)
		except BadRequest as exc:
			status = plex_http_status(exc)
			if attempt == attempts - 1 or status not in PLEX_TRANSIENT_STATUSES:
				raise
			log.warning(
				f"[PLEX URL] Server busy, retrying "
				f"server_id={row_get(server_row, 'id', '?')} name={row_get(server_row, 'name', '?')} "
				f"HTTP={status} attempt={attempt + 1}/{attempts}"
			)
			time.sleep(2 ** attempt)
