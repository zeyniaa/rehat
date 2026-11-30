from __future__ import annotations

import csv
import difflib
import io
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

from .config import Settings

DEFAULT_SYNC_SOURCES: tuple[str, ...] = (
    "https://raw.githubusercontent.com/zakiego/data-pusdatin-kemenkes/master/rumah_sakit.csv",
    "https://raw.githubusercontent.com/zakiego/dataset-sebaran-covid19goid/main/nasional/rumah_sakit.csv",
)

_ABBREVIATIONS: dict[str, str] = {
    "rs": "rumah sakit",
    "rsu": "rumah sakit umum",
    "rsud": "rumah sakit umum daerah",
    "rsup": "rumah sakit umum pusat",
    "rsia": "rumah sakit ibu anak",
    "rsb": "rumah sakit bersalin",
    "rsj": "rumah sakit jiwa",
    "rsk": "rumah sakit khusus",
    "pusk": "puskesmas",
    "kab": "kabupaten",
    "adm": "administrasi",
    "tangsel": "tangerang selatan",
    "jaksel": "jakarta selatan",
    "jakpus": "jakarta pusat",
    "jakbar": "jakarta barat",
    "jaktim": "jakarta timur",
    "jakut": "jakarta utara",
    "dkijakarta": "dki jakarta",
    "yogya": "yogyakarta",
    "jogja": "yogyakarta",
    "sby": "surabaya",
    "bdg": "bandung",
    "smg": "semarang",
    "mdn": "medan",
    "mks": "makassar",
}

_FACILITY_STOPWORDS = frozenset({
    "rumah", "sakit", "umum", "daerah", "pusat", "ibu", "dan", "anak",
    "khusus", "klinik", "pratama", "utama", "puskesmas", "balai", "pengobatan",
    "kota", "kabupaten", "administrasi", "provinsi", "indonesia", "pt", "yayasan",
    "dr", "dokter", "prof", "h", "hj", "kh",
})

_CITY_STOPWORDS = frozenset({"kota", "kabupaten", "administrasi", "provinsi", "daerah", "khusus"})

_HEALTHCARE_OSM_VALUES = frozenset({"hospital", "clinic", "doctors", "healthcare", "health_centre", "health_center"})
_MEDICAL_TITLE_RE = re.compile(r"\b(?:dr|drg|prof\.?\s*dr)\b|\bsp\.[a-z]{1,6}\b", re.IGNORECASE)
_SIP_PATTERN_RE = re.compile(r"[a-z0-9]{2,}(?:[./-][a-z0-9]{1,}){1,}|^\d{6,}$", re.IGNORECASE)


def _utc_now_ts() -> float:
    return time.time()


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.parent / (".pending-" + secrets.token_hex(8))
    try:
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.chmod(0o600)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def normalize_text(text: str) -> str:
    """Normalize Indonesian facility/city text and expand common abbreviations."""
    raw = re.sub(r"[^a-z0-9]+", " ", (text or "").casefold()).strip()
    if not raw:
        return ""
    tokens: list[str] = []
    for tok in raw.split():
        expanded = _ABBREVIATIONS.get(tok, tok)
        tokens.extend(expanded.split())
    return " ".join(tokens)


def core_tokens(text: str, stopwords: frozenset[str] = _FACILITY_STOPWORDS) -> list[str]:
    norm = normalize_text(text)
    return [tok for tok in norm.split() if tok not in stopwords and len(tok) >= 2]


def facility_similarity(query_name: str, candidate_name: str) -> float:
    """Score similarity between two facility names (0.0..1.0)."""
    norm_q = normalize_text(query_name)
    norm_c = normalize_text(candidate_name)
    if not norm_q or not norm_c:
        return 0.0
    if norm_q == norm_c:
        return 1.0

    q_core = core_tokens(query_name, _FACILITY_STOPWORDS)
    c_core = core_tokens(candidate_name, _FACILITY_STOPWORDS)
    if not q_core or not c_core:
        return difflib.SequenceMatcher(None, norm_q, norm_c).ratio() * 0.85

    q_str = " ".join(q_core)
    c_str = " ".join(c_core)
    if q_str == c_str:
        return 0.98

    q_set = {t for t in q_core if len(t) >= 3}
    c_set = {t for t in c_core if len(t) >= 3}
    overlap = (len(q_set & c_set) / max(len(q_set), len(c_set))) if (q_set and c_set) else 0.0
    seq = difflib.SequenceMatcher(None, q_str, c_str).ratio()

    if q_set and q_set <= c_set and len(q_set) >= 2:
        return max(0.92, seq, overlap)
    if c_set and c_set <= q_set and len(c_set) >= 2:
        return max(0.92, seq, overlap)
    return max(seq, overlap * 0.95)


def location_matches(query_location: str, candidate_city: str, candidate_province: str = "", candidate_address: str = "") -> bool:
    """Return True if the query city/address aligns with the directory city/province/address."""
    q_tokens = set(core_tokens(query_location, _CITY_STOPWORDS))
    if not q_tokens:
        return False
    target_text = " ".join(part for part in (candidate_city, candidate_province, candidate_address) if part)
    t_tokens = set(core_tokens(target_text, _CITY_STOPWORDS))
    if not t_tokens:
        return False
    meaningful_q = {t for t in q_tokens if len(t) >= 3}
    meaningful_t = {t for t in t_tokens if len(t) >= 3}
    if meaningful_q and meaningful_t and meaningful_q <= meaningful_t:
        return True
    if meaningful_q & meaningful_t:
        # Guard against generic shared directional words like "selatan"/"barat" alone.
        non_dir = (meaningful_q & meaningful_t) - {"utara", "selatan", "timur", "barat", "tengah", "pusat"}
        if non_dir:
            return True
    q_joined = "".join(sorted(q_tokens))
    t_joined = "".join(sorted(t_tokens))
    return bool(q_joined and t_joined and (q_joined in t_joined or t_joined in q_joined))


def _pick_column(row: dict[str, Any], candidates: tuple[str, ...]) -> str:
    lowered = {str(k).strip().casefold(): v for k, v in row.items() if k is not None}
    for key in candidates:
        val = lowered.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    return ""


def parse_facility_payload(raw_text: str, source_name: str = "sync") -> list[dict[str, str]]:
    """Parse CSV or JSON facility directory payload into normalized records."""
    stripped = raw_text.lstrip("\ufeff \t\r\n")
    rows: list[dict[str, Any]] = []
    if stripped.startswith(("[", "{")):
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            for key in ("data", "records", "facilities", "results"):
                if isinstance(parsed.get(key), list):
                    rows = [item for item in parsed[key] if isinstance(item, dict)]
                    break
        elif isinstance(parsed, list):
            rows = [item for item in parsed if isinstance(item, dict)]
    else:
        reader = csv.DictReader(io.StringIO(stripped))
        rows = [dict(row) for row in reader if isinstance(row, dict)]

    records: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        name = _pick_column(row, ("nama", "name", "nama_rs", "nama_faskes", "facility_name", "official_name"))
        if not name:
            continue
        city = _pick_column(row, ("wilayah", "kota", "kabupaten", "kota_kab", "city", "lokasi"))
        province = _pick_column(row, ("provinsi", "province", "propinsi"))
        address = _pick_column(row, ("alamat", "address"))
        code = _pick_column(row, ("kode_rs", "kode", "code", "facility_code", "id"))
        ftype = _pick_column(row, ("tipe", "jenis", "type", "facility_type", "kelas")) or "RS"
        key = (normalize_text(name), normalize_text(city))
        if key in seen:
            continue
        seen.add(key)
        records.append({
            "official_name": name,
            "facility_type": ftype,
            "city": city,
            "province": province,
            "address": address,
            "facility_code": code,
            "source": source_name,
        })
    return records


class LocalFacilityCache:
    """Atomic JSON-backed local cache for synced official facilities and TTL live lookups."""

    def __init__(self, runtime_dir: Path, *, ttl_days: int = 90):
        self.dir = runtime_dir / "directory"
        self.snapshot_path = self.dir / "facilities_snapshot.json"
        self.live_path = self.dir / "live_cache.json"
        self.ttl_seconds = max(1, ttl_days) * 86400
        self._lock = threading.RLock()
        self._snapshot_records: list[dict[str, str]] = []
        self._snapshot_meta: dict[str, Any] = {"synced_at": None, "sources": []}
        self._live_entries: dict[str, dict[str, Any]] = {}
        self._token_index: dict[str, list[int]] = {}
        self.reload()

    def reload(self) -> None:
        with self._lock:
            self._snapshot_records = []
            self._snapshot_meta = {"synced_at": None, "sources": []}
            if self.snapshot_path.is_file():
                try:
                    data = json.loads(self.snapshot_path.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and isinstance(data.get("records"), list):
                        self._snapshot_records = [r for r in data["records"] if isinstance(r, dict) and r.get("official_name")]
                        self._snapshot_meta = {
                            "synced_at": data.get("synced_at"),
                            "sources": data.get("sources") or [],
                        }
                except (OSError, ValueError):
                    pass

            self._live_entries = {}
            if self.live_path.is_file():
                try:
                    data = json.loads(self.live_path.read_text(encoding="utf-8"))
                    now_ts = _utc_now_ts()
                    entries = data.get("entries") if isinstance(data, dict) else None
                    if isinstance(entries, dict):
                        self._live_entries = {
                            k: v for k, v in entries.items()
                            if isinstance(v, dict) and float(v.get("expires_at", 0)) > now_ts and v.get("official_name")
                        }
                except (OSError, ValueError):
                    pass
            self._rebuild_index()

    def _rebuild_index(self) -> None:
        index: dict[str, list[int]] = {}
        for idx, rec in enumerate(self._snapshot_records):
            for tok in set(core_tokens(rec["official_name"], _FACILITY_STOPWORDS)):
                index.setdefault(tok, []).append(idx)
        self._token_index = index

    def save_snapshot(self, records: list[dict[str, str]], *, sources: list[str] | None = None) -> None:
        with self._lock:
            payload = {
                "synced_at": _utc_iso(),
                "record_count": len(records),
                "sources": sources or [],
                "records": records,
            }
            _atomic_write_json(self.snapshot_path, payload)
            self._snapshot_records = list(records)
            self._snapshot_meta = {"synced_at": payload["synced_at"], "sources": payload["sources"]}
            self._rebuild_index()

    def save_live_entry(self, query_name: str, query_city: str, record: dict[str, str]) -> None:
        with self._lock:
            now_ts = _utc_now_ts()
            key = f"{normalize_text(query_name)}|{normalize_text(query_city)}"
            self._live_entries = {
                k: v for k, v in self._live_entries.items()
                if float(v.get("expires_at", 0)) > now_ts
            }
            self._live_entries[key] = {
                **record,
                "cached_at": _utc_iso(),
                "expires_at": now_ts + self.ttl_seconds,
            }
            _atomic_write_json(self.live_path, {"entries": self._live_entries})

    def sync_snapshot(
        self,
        urls: tuple[str, ...] | list[str] | None = None,
        *,
        min_records: int = 500,
        timeout: float = 20.0,
        fetcher: Callable[[str], str] | None = None,
    ) -> dict[str, Any]:
        target_urls = tuple(urls) if urls else DEFAULT_SYNC_SOURCES
        collected: list[dict[str, str]] = []
        seen: set[tuple[str, str]] = set()
        used_sources: list[str] = []
        errors: list[str] = []

        for url in target_urls:
            try:
                if fetcher is not None:
                    text = fetcher(url)
                else:
                    with httpx.Client(timeout=timeout, follow_redirects=True, trust_env=False) as client:
                        resp = client.get(url, headers={"User-Agent": "MedikaDirectorySync/1.0"})
                        resp.raise_for_status()
                        text = resp.text
                parsed = parse_facility_payload(text, source_name="kemkes_auto_sync")
                if parsed:
                    used_sources.append(url)
                    for rec in parsed:
                        key = (normalize_text(rec["official_name"]), normalize_text(rec.get("city", "")))
                        if key not in seen:
                            seen.add(key)
                            collected.append(rec)
                    # One primary national RS dataset is sufficient when it satisfies the threshold.
                    if len(collected) >= min_records:
                        break
            except Exception as exc:
                errors.append(f"{url}: {type(exc).__name__}")

        if len(collected) < min_records:
            raise ValueError(
                f"Data faskes hasil unduhan ({len(collected)}) di bawah batas minimum ({min_records}); cache lama dipertahankan."
            )

        self.save_snapshot(collected, sources=used_sources)
        return {
            "synced_at": self._snapshot_meta["synced_at"],
            "record_count": len(collected),
            "sources_used": used_sources,
            "errors": errors,
        }

    def lookup(self, facility_name: str, city: str | None = None) -> list[tuple[float, dict[str, Any]]]:
        """Return matching facility records sorted by confidence descending."""
        with self._lock:
            now_ts = _utc_now_ts()
            q_tokens = set(core_tokens(facility_name, _FACILITY_STOPWORDS))
            candidate_indices: set[int] = set()
            for tok in q_tokens:
                candidate_indices.update(self._token_index.get(tok, ()))

            matches: list[tuple[float, dict[str, Any]]] = []
            for idx in candidate_indices:
                rec = self._snapshot_records[idx]
                sim = facility_similarity(facility_name, rec["official_name"])
                if sim >= 0.84:
                    matches.append((sim, rec))

            for entry in self._live_entries.values():
                if float(entry.get("expires_at", 0)) <= now_ts:
                    continue
                sim = facility_similarity(facility_name, entry["official_name"])
                if sim >= 0.84:
                    matches.append((sim, entry))

            def sort_key(item: tuple[float, dict[str, Any]]) -> tuple[int, float]:
                sim, rec = item
                city_hit = 1 if (city and location_matches(city, rec.get("city", ""), rec.get("province", ""), rec.get("address", ""))) else 0
                return (city_hit, sim)

            matches.sort(key=sort_key, reverse=True)
            return matches

    def stats(self) -> dict[str, Any]:
        with self._lock:
            now_ts = _utc_now_ts()
            active_live = sum(1 for v in self._live_entries.values() if float(v.get("expires_at", 0)) > now_ts)
            return {
                "snapshot_records": len(self._snapshot_records),
                "live_cache_records": active_live,
                "synced_at": self._snapshot_meta.get("synced_at"),
            }


class NominatimFallbackAdapter:
    """Privacy-preserving live lookup adapter using ONLY (facility_name, city)."""

    URL = "https://nominatim.openstreetmap.org/search"

    def __init__(self, *, timeout: float = 2.5):
        self.timeout = timeout
        self._lock = threading.Lock()
        self._last_request_at = 0.0

    def lookup(self, facility_name: str, city: str | None = None) -> dict[str, str] | None:
        clean_name = (facility_name or "").strip()
        if not clean_name:
            return None
        query = f"{clean_name} {city.strip()}" if (city and city.strip()) else clean_name

        with self._lock:
            elapsed = time.monotonic() - self._last_request_at
            if elapsed < 1.0 and self._last_request_at > 0:
                time.sleep(1.0 - elapsed)
            try:
                with httpx.Client(timeout=self.timeout, follow_redirects=False, trust_env=False) as client:
                    response = client.get(
                        self.URL,
                        params={
                            "q": query,
                            "countrycodes": "id",
                            "format": "jsonv2",
                            "addressdetails": 1,
                            "limit": 5,
                        },
                        headers={"User-Agent": "MedikaFacilityLookup/1.0 (local-verification-server)"},
                    )
                self._last_request_at = time.monotonic()
                if not response.is_success:
                    return None
                items = response.json()
            except Exception:
                self._last_request_at = time.monotonic()
                return None

        if not isinstance(items, list):
            return None

        for item in items:
            if not isinstance(item, dict):
                continue
            category = str(item.get("category", "")).casefold()
            osm_type = str(item.get("type", "")).casefold()
            if category not in {"amenity", "healthcare"} or osm_type not in _HEALTHCARE_OSM_VALUES:
                continue
            display_name = str(item.get("display_name") or "")
            candidate_name = str(item.get("name") or display_name.split(",", 1)[0]).strip()
            if facility_similarity(clean_name, candidate_name) < 0.84:
                continue
            addr = item.get("address") if isinstance(item.get("address"), dict) else {}
            found_city = str(
                addr.get("city")
                or addr.get("town")
                or addr.get("county")
                or addr.get("municipality")
                or addr.get("state_district")
                or ""
            ).strip()
            found_province = str(addr.get("state") or "").strip()
            if city and found_city and not location_matches(city, found_city, found_province, display_name):
                continue
            return {
                "official_name": candidate_name,
                "facility_type": "Klinik" if osm_type in {"clinic", "doctors"} else "RS",
                "city": found_city or (city or ""),
                "province": found_province,
                "address": display_name[:280],
                "facility_code": str(item.get("osm_id") or ""),
                "source": "live_places_cache",
            }
        return None


class LocalDoctorVerifier:
    """Pluggable doctor verification adapter (local format + QR cross-check; SATUSEHAT-ready)."""

    def verify(
        self,
        doctor_name: str | None,
        sip_number: str | None,
        facility_name: str | None = None,
        qr_text: str | None = None,
    ) -> dict[str, str]:
        name = (doctor_name or "").strip()
        sip = (sip_number or "").strip()
        if name and qr_text:
            doc_tokens = [t for t in core_tokens(name, frozenset({"dr", "drg", "prof", "sp"})) if len(t) >= 3]
            qr_norm = normalize_text(qr_text)
            if doc_tokens and all(tok in qr_norm for tok in doc_tokens[:2]):
                return {"doctor_status": "verified_qr", "doctor_source": "qr_payload"}
        has_title = bool(name and _MEDICAL_TITLE_RE.search(name))
        has_sip = bool(sip and _SIP_PATTERN_RE.search(sip))
        if has_title or has_sip:
            return {"doctor_status": "format_valid", "doctor_source": "local_pattern"}
        return {"doctor_status": "unverified", "doctor_source": "local_pattern"}


def qr_matches_issuer(
    qr_decode: dict[str, Any] | None,
    facility_name: str | None,
    doctor_name: str | None,
    letter_number: str | None,
) -> bool:
    """Check if a locally decoded QR payload links cleanly to the issuing facility/doctor/letter."""
    if not qr_decode or not qr_decode.get("detected"):
        return False
    raw_text = str(qr_decode.get("decoded_text") or "")
    domain = str(qr_decode.get("domain") or "")
    if not raw_text:
        return False

    combined_norm = normalize_text(raw_text)
    domain_compact = re.sub(r"[^a-z0-9]+", "", domain.casefold())

    if facility_name:
        fac_tokens = [t for t in core_tokens(facility_name, _FACILITY_STOPWORDS) if len(t) >= 3]
        if fac_tokens and all(t in combined_norm for t in fac_tokens[:2]):
            return True
        if domain_compact and any(t in domain_compact for t in fac_tokens):
            return True

    if doctor_name:
        doc_tokens = [t for t in core_tokens(doctor_name, frozenset({"dr", "drg", "prof", "sp"})) if len(t) >= 3]
        if doc_tokens and sum(1 for t in doc_tokens if t in combined_norm) >= min(2, len(doc_tokens)):
            return True

    if letter_number:
        compact_no = re.sub(r"[^a-z0-9]+", "", letter_number.casefold())
        compact_qr = re.sub(r"[^a-z0-9]+", "", raw_text.casefold())
        if len(compact_no) >= 5 and compact_no in compact_qr:
            return True

    return False


class EntityDirectory:
    """Adaptive entity verifier combining local auto-synced cache, live TTL fallback, and doctor adapter."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        cache: LocalFacilityCache | None = None,
        live_adapter: NominatimFallbackAdapter | Any | None = None,
        doctor_verifier: LocalDoctorVerifier | Any | None = None,
    ):
        self.settings = settings or Settings()
        self.cache = cache or LocalFacilityCache(self.settings.runtime, ttl_days=self.settings.directory_ttl_days)
        self.live_adapter = live_adapter if live_adapter is not None else NominatimFallbackAdapter(timeout=self.settings.directory_timeout)
        self.doctor_verifier = doctor_verifier if doctor_verifier is not None else LocalDoctorVerifier()

    def verify(self, raw_fields: dict[str, Any], qr_decode: dict[str, Any] | None = None) -> dict[str, Any]:
        facility_name = raw_fields.get("facility_name")
        facility_name = facility_name.strip() if isinstance(facility_name, str) else ""
        city_candidates = [
            raw_fields.get("facility_city"),
            raw_fields.get("issue_city"),
            raw_fields.get("facility_address"),
        ]
        query_city = next((c.strip() for c in city_candidates if isinstance(c, str) and c.strip()), "")
        explicit_city = next(
            (c.strip() for c in (raw_fields.get("facility_city"), raw_fields.get("issue_city")) if isinstance(c, str) and c.strip()),
            "",
        )

        qr_matched = qr_matches_issuer(
            qr_decode,
            facility_name or None,
            raw_fields.get("doctor_name") if isinstance(raw_fields.get("doctor_name"), str) else None,
            raw_fields.get("letter_number") if isinstance(raw_fields.get("letter_number"), str) else None,
        )
        doc_info = self.doctor_verifier.verify(
            raw_fields.get("doctor_name") if isinstance(raw_fields.get("doctor_name"), str) else None,
            raw_fields.get("sip_number") if isinstance(raw_fields.get("sip_number"), str) else None,
            facility_name or None,
            str(qr_decode.get("decoded_text") or "") if qr_decode else None,
        )

        facility_status = "unverified"
        matched_record: dict[str, Any] | None = None

        if facility_name:
            candidates = self.cache.lookup(facility_name, query_city or None)
            if candidates:
                best_sim, best_rec = candidates[0]
                if query_city:
                    city_hit = next(
                        (
                            (sim, rec) for sim, rec in candidates
                            if location_matches(query_city, rec.get("city", ""), rec.get("province", ""), rec.get("address", ""))
                        ),
                        None,
                    )
                    if city_hit is not None:
                        sim, rec = city_hit
                        is_live = rec.get("source") == "live_places_cache"
                        facility_status = "matched_live" if is_live else "matched"
                        matched_record = {**rec, "match_confidence": round(sim, 3)}
                    else:
                        # Only flag city_mismatch when the name match is specific (non-generic) and
                        # every matched directory entry has an explicit city/province conflicting with the letter.
                        fac_core = core_tokens(facility_name, _FACILITY_STOPWORDS)
                        specific_match = best_sim >= 0.90 and len(fac_core) >= 2
                        has_known_city = bool(best_rec.get("city") or best_rec.get("province"))
                        if specific_match and explicit_city and has_known_city:
                            facility_status = "city_mismatch"
                            matched_record = {**best_rec, "match_confidence": round(best_sim, 3)}
                        else:
                            facility_status = "matched_name_only"
                            matched_record = {**best_rec, "match_confidence": round(best_sim, 3)}
                else:
                    facility_status = "matched_name_only"
                    matched_record = {**best_rec, "match_confidence": round(best_sim, 3)}
            elif self.settings.live_directory:
                # Send ONLY facility_name and city; never patient identity, diagnosis, or images.
                live_rec = self.live_adapter.lookup(facility_name, explicit_city or None)
                if live_rec:
                    try:
                        self.cache.save_live_entry(facility_name, explicit_city, live_rec)
                    except OSError:
                        pass
                    facility_status = "matched_live"
                    matched_record = {
                        **live_rec,
                        "match_confidence": round(facility_similarity(facility_name, live_rec["official_name"]), 3),
                    }

        return {
            "facility_status": facility_status,
            "matched_record": matched_record,
            "qr_matches_issuer": qr_matched,
            **doc_info,
        }

    def status(self) -> dict[str, Any]:
        stats = self.cache.stats()
        return {
            **stats,
            "live_fallback_enabled": bool(self.settings.live_directory),
        }
