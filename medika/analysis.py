from __future__ import annotations

import re
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .provider import PROMPT_VERSION, ProviderError

POLICY_VERSION = "medika-decision-v4"
PASS_THRESHOLD = 80
MAX_SCORE = 100
MAX_REST_DAYS = 7
EXTENDED_REST_DAYS = 14
MAX_ISSUE_DATE_DIFF_DAYS = 3
EXTENDED_ISSUE_DATE_DIFF_DAYS = 7

MONTHS_ID = {
    "januari": 1,
    "februari": 2,
    "maret": 3,
    "april": 4,
    "mei": 5,
    "juni": 6,
    "juli": 7,
    "agustus": 8,
    "september": 9,
    "oktober": 10,
    "november": 11,
    "desember": 12,
}

_DATE_TEXT_RE = re.compile(
    r"\b(\d{1,2})\s+(januari|februari|maret|april|mei|juni|juli|agustus|september|oktober|november|desember)\s+(\d{4})\b",
    re.IGNORECASE,
)
_DATE_NUM_RE = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b")
_STOPWORDS = frozenset({
    "rs", "rsu", "rsud", "rsia", "rumah", "sakit", "klinik", "puskesmas",
    "pratama", "utama", "kota", "kab", "kabupaten", "prov", "provinsi",
    "dr", "dokter", "jl", "jalan", "no", "nomor", "kec", "kecamatan",
    "kel", "kelurahan",
})


class Extracted(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)
    document_type: Literal["sick_letter", "health_letter", "visit_letter", "prescription", "referral", "receipt", "blank_form", "other", "unknown"]
    transcribed_text: str = Field(default="", max_length=8000)
    patient_name: str | None = Field(default=None, max_length=200)
    doctor_name: str | None = Field(default=None, max_length=200)
    facility_name: str | None = Field(default=None, max_length=200)
    facility_address: str | None = Field(default=None, max_length=300)
    facility_city: str | None = Field(default=None, max_length=120)
    issue_city: str | None = Field(default=None, max_length=120)
    stamp_text: str | None = Field(default=None, max_length=200)
    letter_number: str | None = Field(default=None, max_length=120)
    sip_number: str | None = Field(default=None, max_length=120)
    raw_issue_date: str | None = Field(default=None, max_length=120)
    raw_rest_start: str | None = Field(default=None, max_length=120)
    raw_rest_end: str | None = Field(default=None, max_length=120)
    raw_rest_days: str | None = Field(default=None, max_length=120)
    issue_date: str | None = Field(default=None, max_length=40)
    rest_start: str | None = Field(default=None, max_length=40)
    rest_end: str | None = Field(default=None, max_length=40)
    rest_days: int | None = Field(default=None, ge=0, le=3650)
    sick_statement: str | None = Field(default=None, max_length=500)
    has_signature: bool | None = None
    has_qr_code: bool | None = None
    has_stamp: bool | None = None
    image_quality: Literal["clear", "blurry", "dark_or_glare", "cropped"] = "clear"
    cropped_critical_area: bool = False
    uncertainties: list[str] = Field(default_factory=list, max_length=12)
    summary: str = Field(max_length=1000)


def compact(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def supported(value: str, text: str) -> bool:
    # Normalize only whitespace; do not invent spelling or names.
    return re.sub(r"\s+", "", value).casefold() in re.sub(r"\s+", "", text).casefold()


def tokens_overlap(a: str, b: str) -> bool:
    """Compare two facility/city strings using meaningful alphanumeric tokens."""
    tokens_a = [t for t in re.findall(r"[a-z0-9]+", a.casefold()) if t not in _STOPWORDS]
    tokens_b = [t for t in re.findall(r"[a-z0-9]+", b.casefold()) if t not in _STOPWORDS]
    if not tokens_a or not tokens_b:
        ca = re.sub(r"[^a-z0-9]+", "", a.casefold())
        cb = re.sub(r"[^a-z0-9]+", "", b.casefold())
        return bool(ca and cb and (ca in cb or cb in ca))
    meaningful_a = {t for t in tokens_a if len(t) >= 3}
    meaningful_b = {t for t in tokens_b if len(t) >= 3}
    if meaningful_a & meaningful_b:
        return True
    joined_a = "".join(tokens_a)
    joined_b = "".join(tokens_b)
    return bool(joined_a and joined_b and (joined_a in joined_b or joined_b in joined_a))


def find_impossible_calendar_dates(texts: list[str | None]) -> list[str]:
    """Detect non-existent calendar dates (e.g. 31 Februari 2026) in raw text."""
    found: list[str] = []
    for raw in texts:
        if not raw:
            continue
        for match in _DATE_TEXT_RE.finditer(raw):
            day, month_name, year = int(match.group(1)), match.group(2).casefold(), int(match.group(3))
            month = MONTHS_ID[month_name]
            try:
                date(year, month, day)
            except ValueError:
                found.append(match.group(0))
        for match in _DATE_NUM_RE.finditer(raw):
            day, month, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
            try:
                date(year, month, day)
            except ValueError:
                found.append(match.group(0))
    return list(dict.fromkeys(found))


def build_blank_decision(signals: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return a deterministic failed decision for blank documents without calling the LLM."""
    checks = [{
        "code": "image_readable",
        "label": "Kualitas & keterbacaan gambar",
        "kind": "hard_gate",
        "passed": False,
        "status": "fail",
        "points": None,
        "max_points": None,
        "hard_fail": True,
        "detail": "Gambar atau halaman dokumen tampak kosong atau tidak memuat tinta tulisan yang cukup.",
    }]
    return {
        "passed": False,
        "status": "fail",
        "score": 0,
        "max_score": MAX_SCORE,
        "threshold": PASS_THRESHOLD,
        "hard_gates_passed": False,
        "failed_hard_gates": ["image_readable"],
        "passed_count": 0,
        "total_checks": 1,
        "failed_checks": ["image_readable"],
        "partial_checks": [],
        "fields": {},
        "checks": checks,
        "reasons": [f"{checks[0]['label']}: {checks[0]['detail']}"],
        "authenticity": "not_verified",
        "tampering": "not_assessed",
        "policy_version": POLICY_VERSION,
        "prompt_version": PROMPT_VERSION,
        "signals": signals or {},
        "verification_signals": {
            "qr_decode": (signals or {}).get("qr_decode") or {"detected": False, "payloads": [], "decoded_text": None, "domain": None},
            "directory_lookup": (signals or {}).get("directory_lookup") or {"facility_status": "unverified", "matched_record": None, "qr_matches_issuer": False, "doctor_status": "unverified"},
        },
    }


def decide(raw: dict, signals: dict[str, Any] | None = None) -> dict:
    try:
        fields = Extracted.model_validate(raw)
    except ValidationError:
        raise ProviderError("Informasi dari model tidak sesuai kontrak pemeriksaan. Hasil belum dapat dinilai.") from None

    sig = signals or {}
    text = fields.transcribed_text or ""
    checks: list[dict[str, Any]] = []

    def add_gate(code: str, label: str, ok: bool, detail: str) -> None:
        checks.append({
            "code": code,
            "label": label,
            "kind": "hard_gate",
            "passed": bool(ok),
            "status": "pass" if ok else "fail",
            "points": None,
            "max_points": None,
            "hard_fail": not bool(ok),
            "detail": detail,
        })

    def add_weighted(
        code: str,
        label: str,
        points: int,
        max_points: int,
        status: Literal["pass", "partial", "fail"],
        detail: str,
        *,
        hard_fail: bool = False,
    ) -> None:
        checks.append({
            "code": code,
            "label": label,
            "kind": "weighted",
            "passed": status == "pass",
            "status": status,
            "points": points,
            "max_points": max_points,
            "hard_fail": hard_fail,
            "detail": detail,
        })

    # === HARD GATES ===
    # 1. Image quality & readability
    if sig.get("is_blank"):
        add_gate("image_readable", "Kualitas & keterbacaan gambar", False, "Dokumen tampak kosong.")
    elif fields.image_quality != "clear":
        quality_msg = {
            "blurry": "Gambar terlalu buram untuk memastikan seluruh isi surat.",
            "dark_or_glare": "Gambar terlalu gelap atau tertutup pantulan cahaya.",
            "cropped": "Sebagian area dokumen tampak terpotong.",
        }.get(fields.image_quality, "Kualitas gambar belum cukup jelas.")
        add_gate("image_readable", "Kualitas & keterbacaan gambar", False, quality_msg)
    elif fields.cropped_critical_area:
        add_gate("image_readable", "Kualitas & keterbacaan gambar", False, "Area penting (tanggal atau blok pengesahan) terpotong.")
    elif len(text.strip()) < 25:
        add_gate("image_readable", "Kualitas & keterbacaan gambar", False, "Teks yang terbaca pada gambar terlalu sedikit.")
    else:
        add_gate("image_readable", "Kualitas & keterbacaan gambar", True, "Gambar jelas, utuh, dan teks utama terbaca.")

    # 2. Document type
    if fields.document_type == "sick_letter":
        add_gate("document_type", "Jenis dokumen", True, "Dokumen dikenali sebagai surat keterangan sakit.")
    elif fields.document_type == "unknown":
        add_gate("document_type", "Jenis dokumen", False, "Jenis dokumen belum dapat dikenali dengan jelas.")
    else:
        add_gate("document_type", "Jenis dokumen", False, "Dokumen dikenali sebagai jenis lain, bukan surat keterangan sakit.")

    # 3. Patient identity supported by transcribed text
    if fields.patient_name:
        if not text.strip() or supported(fields.patient_name, text):
            add_gate("patient_name", "Identitas pasien", True, f"Nama pasien terbaca: {fields.patient_name}.")
        else:
            fields.patient_name = None
            add_gate("patient_name", "Identitas pasien", False, "Nama pasien hasil ekstraksi tidak cocok dengan teks yang terbaca.")
    else:
        add_gate("patient_name", "Identitas pasien", False, "Nama pasien belum tersedia atau belum terbaca jelas.")

    # 4. Issuer identity (doctor or facility) & supporting text fields grounded in transcribed text
    for key in ("doctor_name", "facility_name", "facility_address", "facility_city", "issue_city", "letter_number", "sip_number"):
        val = getattr(fields, key)
        if val and text.strip() and not supported(val, text):
            setattr(fields, key, None)
    if fields.has_stamp is not True:
        fields.stamp_text = None

    if fields.doctor_name or fields.facility_name:
        issuer = " · ".join(v for v in (fields.doctor_name, fields.facility_name) if v)
        add_gate("issuer_present", "Keberadaan penerbit", True, f"Penerbit terbaca: {issuer}.")
    else:
        add_gate("issuer_present", "Keberadaan penerbit", False, "Nama dokter maupun fasilitas kesehatan belum terbaca jelas.")

    # 5. Sick statement supported by transcribed text
    if fields.sick_statement and (not text.strip() or supported(fields.sick_statement, text)):
        add_gate("sick_statement", "Keterangan sakit / istirahat", True, fields.sick_statement)
    else:
        add_gate("sick_statement", "Keterangan sakit / istirahat", False, "Pernyataan sakit atau kebutuhan istirahat belum terbaca atau tidak cocok teks.")

    # 6. Dates completeness & calendar validity (catching impossible raw dates)
    parsed_dates: dict[str, date] = {}
    invalid_iso_dates = False
    for key in ("issue_date", "rest_start", "rest_end"):
        val = getattr(fields, key)
        if val:
            try:
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", val):
                    raise ValueError()
                parsed_dates[key] = date.fromisoformat(val)
            except ValueError:
                invalid_iso_dates = True
                setattr(fields, key, None)

    impossible_dates = find_impossible_calendar_dates([
        fields.raw_issue_date,
        fields.raw_rest_start,
        fields.raw_rest_end,
        text,
    ])
    issue_dt = parsed_dates.get("issue_date")
    start_dt = parsed_dates.get("rest_start")
    end_dt = parsed_dates.get("rest_end")

    if impossible_dates:
        add_gate("dates_valid", "Kelengkapan & keabsahan tanggal", False, f"Ditemukan tanggal kalender tidak valid: {', '.join(impossible_dates)}.")
    elif invalid_iso_dates:
        add_gate("dates_valid", "Kelengkapan & keabsahan tanggal", False, "Terdapat tanggal yang tidak dapat diinterpretasikan secara pasti.")
    elif not (issue_dt and start_dt and end_dt and fields.rest_days is not None):
        missing = []
        if not start_dt:
            missing.append("tanggal mulai")
        if not end_dt:
            missing.append("tanggal selesai")
        if fields.rest_days is None:
            missing.append("durasi hari")
        if not issue_dt:
            missing.append("tanggal terbit")
        add_gate("dates_valid", "Kelengkapan & keabsahan tanggal", False, f"Data tanggal belum lengkap atau belum pasti ({', '.join(missing)}).")
    elif fields.rest_days < 1:
        add_gate("dates_valid", "Kelengkapan & keabsahan tanggal", False, f"Durasi istirahat {fields.rest_days} hari tidak valid (minimal 1 hari).")
    else:
        add_gate("dates_valid", "Kelengkapan & keabsahan tanggal", True, "Seluruh tanggal dan durasi terbaca lengkap dan valid di kalender.")

    # 7. Inclusive date consistency
    if start_dt and end_dt and fields.rest_days is not None:
        days = (end_dt - start_dt).days + 1
        if days < 1:
            add_gate("date_consistency", "Konsistensi periode istirahat", False, "Tanggal akhir istirahat mendahului tanggal mulai.")
        elif days != fields.rest_days:
            add_gate("date_consistency", "Konsistensi periode istirahat", False, f"Rentang tanggal berjumlah {days} hari, berbeda dari durasi {fields.rest_days} hari (hitungan inklusif).")
        else:
            add_gate("date_consistency", "Konsistensi periode istirahat", True, f"Rentang tanggal dan durasi konsisten ({days} hari inklusif).")
    else:
        add_gate("date_consistency", "Konsistensi periode istirahat", False, "Tanggal mulai, selesai, atau durasi belum lengkap untuk pencocokan konsistensi.")

    # === WEIGHTED CRITERIA (Total 100 points) ===
    qr_decode = sig.get("qr_decode") if isinstance(sig.get("qr_decode"), dict) else {}
    directory_lookup = sig.get("directory_lookup") if isinstance(sig.get("directory_lookup"), dict) else {}
    facility_status = directory_lookup.get("facility_status") or "unverified"
    matched_record = directory_lookup.get("matched_record") if isinstance(directory_lookup.get("matched_record"), dict) else None
    qr_matched_issuer = bool(directory_lookup.get("qr_matches_issuer"))

    # 1. Authorization (35 points): wet signature or QR/TTE + stamp
    has_sig = fields.has_signature is True
    has_qr = (fields.has_qr_code is True) or bool(qr_decode.get("detected"))
    if fields.has_qr_code is None and qr_decode.get("detected"):
        fields.has_qr_code = True
    has_doctor_auth = has_sig or has_qr
    has_stamp = fields.has_stamp is True

    qr_note = ""
    if qr_decode.get("detected"):
        if qr_decode.get("domain"):
            qr_note = f" terdekode ({qr_decode['domain']})"
        else:
            qr_note = " terdekode lokal"
        if qr_matched_issuer:
            qr_note += " & cocok penerbit"

    if has_doctor_auth and has_stamp:
        auth_parts = []
        if has_sig:
            auth_parts.append("tanda tangan dokter")
        if has_qr:
            auth_parts.append(f"QR/TTE{qr_note}")
        auth_parts.append("stempel fasilitas")
        add_weighted(
            "authorization",
            "Bukti pengesahan (TTD/QR & stempel)",
            35,
            35,
            "pass",
            f"Pengesahan lengkap ({', '.join(auth_parts)}).",
        )
    elif has_doctor_auth and not has_stamp:
        via = (
            f"tanda tangan dan QR/TTE{qr_note}"
            if (has_sig and has_qr)
            else ("tanda tangan dokter" if has_sig else f"QR/TTE dokter{qr_note}")
        )
        add_weighted(
            "authorization",
            "Bukti pengesahan (TTD/QR & stempel)",
            26,
            35,
            "partial",
            f"Terdapat {via}, tetapi stempel fasilitas tidak ditemukan.",
        )
    elif (not has_doctor_auth) and has_stamp:
        add_weighted(
            "authorization",
            "Bukti pengesahan (TTD/QR & stempel)",
            18,
            35,
            "partial",
            "Hanya stempel fasilitas yang terlihat; tanda tangan maupun QR/TTE dokter tidak ditemukan.",
        )
    else:
        add_weighted(
            "authorization",
            "Bukti pengesahan (TTD/QR & stempel)",
            0,
            35,
            "fail",
            "Tidak ditemukan tanda tangan, QR/TTE dokter, maupun stempel fasilitas.",
        )

    # 2. Issuer completeness (15 points)
    if fields.facility_name and fields.doctor_name:
        add_weighted(
            "issuer_completeness",
            "Kelengkapan penerbit (RS & dokter)",
            15,
            15,
            "pass",
            f"Fasilitas ({fields.facility_name}) dan dokter ({fields.doctor_name}) sama-sama terbaca.",
        )
    elif fields.facility_name or fields.doctor_name:
        found_label = fields.facility_name or fields.doctor_name
        missing_label = "nama dokter" if fields.facility_name else "nama fasilitas kesehatan"
        add_weighted(
            "issuer_completeness",
            "Kelengkapan penerbit (RS & dokter)",
            8,
            15,
            "partial",
            f"Hanya {found_label} yang terbaca; {missing_label} tidak tersedia.",
        )
    else:
        add_weighted(
            "issuer_completeness",
            "Kelengkapan penerbit (RS & dokter)",
            0,
            15,
            "fail",
            "Nama fasilitas kesehatan maupun dokter belum terbaca.",
        )

    # 3. Internal & directory issuer consistency (8 points)
    checked_pairs: list[str] = []
    mismatched_pairs: list[str] = []
    if fields.facility_name and fields.stamp_text:
        if tokens_overlap(fields.facility_name, fields.stamp_text):
            checked_pairs.append("nama fasilitas pada kop cocok dengan stempel")
        else:
            mismatched_pairs.append(f"kop ({fields.facility_name}) berbeda dengan teks stempel ({fields.stamp_text})")

    header_loc = fields.facility_city or fields.facility_address
    if fields.issue_city and header_loc:
        if tokens_overlap(fields.issue_city, header_loc):
            checked_pairs.append("kota tanggal terbit cocok dengan lokasi faskes")
        else:
            mismatched_pairs.append(f"kota terbit ({fields.issue_city}) tidak cocok dengan lokasi kop ({header_loc})")

    if facility_status == "city_mismatch" and matched_record:
        mismatched_pairs.append(
            f"referensi faskes mencatat {matched_record.get('official_name')} di {matched_record.get('city') or matched_record.get('province')}"
        )
    elif facility_status in {"matched", "matched_live"} and matched_record:
        source_label = "direktori adaptif" if facility_status == "matched_live" else "referensi faskes Indonesia"
        checked_pairs.append(f"faskes & kota cocok dengan {source_label} ({matched_record.get('official_name')})")
    if qr_matched_issuer:
        checked_pairs.append("payload QR selaras dengan penerbit")

    if mismatched_pairs:
        add_weighted(
            "issuer_consistency",
            "Keterkaitan & referensi penerbit",
            0,
            8,
            "fail",
            f"Ditemukan ketidaksesuaian penerbit: {'; '.join(mismatched_pairs)}.",
        )
    elif checked_pairs:
        add_weighted(
            "issuer_consistency",
            "Keterkaitan & referensi penerbit",
            8,
            8,
            "pass",
            f"Konsisten: {'; '.join(checked_pairs)}.",
        )
    elif facility_status == "matched_name_only" and matched_record:
        add_weighted(
            "issuer_consistency",
            "Keterkaitan & referensi penerbit",
            5,
            8,
            "partial",
            f"Nama faskes cocok dengan referensi ({matched_record.get('official_name')}), tetapi kota belum tersedia untuk verifikasi lokasi.",
        )
    else:
        add_weighted(
            "issuer_consistency",
            "Keterkaitan & referensi penerbit",
            0,
            8,
            "partial",
            "Belum ada teks stempel, kecocokan direktori, atau kota pembanding untuk verifikasi silang.",
        )

    # 4. Supporting administrative details (7 points)
    support_items = []
    if fields.letter_number:
        support_items.append("nomor surat")
    if fields.sip_number:
        support_items.append("SIP/STR dokter")
    if fields.facility_address or fields.facility_city:
        support_items.append("alamat/kota fasilitas")
    if facility_status in {"matched", "matched_live"}:
        support_items.append("tercatat di referensi faskes")
    if len(support_items) >= 2:
        add_weighted(
            "issuer_supporting_details",
            "Atribut administratif penerbit",
            7,
            7,
            "pass",
            f"Memuat {', '.join(support_items)}.",
        )
    elif len(support_items) == 1:
        add_weighted(
            "issuer_supporting_details",
            "Atribut administratif penerbit",
            4,
            7,
            "partial",
            f"Memuat {support_items[0]} (atribut pendukung lainnya tidak tercantum).",
        )
    else:
        add_weighted(
            "issuer_supporting_details",
            "Atribut administratif penerbit",
            0,
            7,
            "partial",
            "Nomor surat, SIP/STR, alamat fasilitas, maupun kecocokan referensi tidak terbaca.",
        )

    # 5. Reasonable rest duration (10 points; >14 days or <1 day is hard fail)
    if fields.rest_days is None or fields.rest_days < 1:
        add_weighted(
            "duration_reasonable",
            f"Kewajaran durasi (1–{MAX_REST_DAYS} hari)",
            0,
            10,
            "fail",
            "Durasi istirahat belum terbaca atau kurang dari 1 hari.",
            hard_fail=True,
        )
    elif fields.rest_days <= MAX_REST_DAYS:
        add_weighted(
            "duration_reasonable",
            f"Kewajaran durasi (1–{MAX_REST_DAYS} hari)",
            10,
            10,
            "pass",
            f"Durasi istirahat {fields.rest_days} hari berada dalam batas wajar.",
        )
    elif fields.rest_days <= EXTENDED_REST_DAYS:
        add_weighted(
            "duration_reasonable",
            f"Kewajaran durasi (1–{MAX_REST_DAYS} hari)",
            5,
            10,
            "partial",
            f"Durasi istirahat {fields.rest_days} hari melampaui batas standar {MAX_REST_DAYS} hari (maksimal toleransi {EXTENDED_REST_DAYS} hari).",
        )
    else:
        add_weighted(
            "duration_reasonable",
            f"Kewajaran durasi (1–{MAX_REST_DAYS} hari)",
            0,
            10,
            "fail",
            f"Durasi istirahat {fields.rest_days} hari melebihi batas maksimal {EXTENDED_REST_DAYS} hari.",
            hard_fail=True,
        )

    # 6. Reasonable issue date vs rest start (10 points; >7 days is hard fail)
    if issue_dt and start_dt:
        diff_days = abs((issue_dt - start_dt).days)
        if diff_days <= MAX_ISSUE_DATE_DIFF_DAYS:
            add_weighted(
                "issue_date_reasonable",
                f"Kewajaran tanggal terbit (±{MAX_ISSUE_DATE_DIFF_DAYS} hari)",
                10,
                10,
                "pass",
                f"Tanggal terbit selisih {diff_days} hari dari tanggal mulai istirahat.",
            )
        elif diff_days <= EXTENDED_ISSUE_DATE_DIFF_DAYS:
            add_weighted(
                "issue_date_reasonable",
                f"Kewajaran tanggal terbit (±{MAX_ISSUE_DATE_DIFF_DAYS} hari)",
                5,
                10,
                "partial",
                f"Tanggal surat terpaut {diff_days} hari dari mulai istirahat (toleransi lanjut ±{EXTENDED_ISSUE_DATE_DIFF_DAYS} hari).",
            )
        else:
            add_weighted(
                "issue_date_reasonable",
                f"Kewajaran tanggal terbit (±{MAX_ISSUE_DATE_DIFF_DAYS} hari)",
                0,
                10,
                "fail",
                f"Tanggal surat terpaut {diff_days} hari dari mulai istirahat (melebihi batas ±{EXTENDED_ISSUE_DATE_DIFF_DAYS} hari).",
                hard_fail=True,
            )
    else:
        add_weighted(
            "issue_date_reasonable",
            f"Kewajaran tanggal terbit (±{MAX_ISSUE_DATE_DIFF_DAYS} hari)",
            0,
            10,
            "fail",
            "Tanggal terbit atau tanggal mulai istirahat belum tersedia untuk dicek.",
            hard_fail=True,
        )

    # 7. Reading clarity / uncertainties (15 points)
    if not fields.uncertainties:
        add_weighted(
            "no_uncertainties",
            "Kejelasan pembacaan",
            15,
            15,
            "pass",
            "Tidak ada catatan keraguan kritis pada pembacaan dokumen.",
        )
    elif len(fields.uncertainties) == 1:
        add_weighted(
            "no_uncertainties",
            "Kejelasan pembacaan",
            8,
            15,
            "partial",
            f"Ada 1 catatan keraguan pembacaan: {fields.uncertainties[0]}",
        )
    else:
        add_weighted(
            "no_uncertainties",
            "Kejelasan pembacaan",
            0,
            15,
            "fail",
            "; ".join(fields.uncertainties),
        )

    score = sum(c["points"] for c in checks if c["kind"] == "weighted" and c["points"] is not None)
    failed_hard_gates = [c["code"] for c in checks if c["hard_fail"]]
    hard_gates_passed = len(failed_hard_gates) == 0
    passed = hard_gates_passed and (score >= PASS_THRESHOLD)
    status = "pass" if passed else "fail"
    failed_checks = [c["code"] for c in checks if c["status"] == "fail"]
    partial_checks = [c["code"] for c in checks if c["status"] == "partial"]
    passed_count = sum(1 for c in checks if c["status"] == "pass")

    if passed:
        if partial_checks:
            reasons = [f"Skor {score}/{MAX_SCORE} memenuhi ambang ({PASS_THRESHOLD}) dengan catatan parsial pada {len(partial_checks)} aspek."]
        else:
            reasons = [f"Seluruh syarat wajib terpenuhi dengan skor {score}/{MAX_SCORE} (ambang {PASS_THRESHOLD})."]
    else:
        reasons = [f"{c['label']}: {c['detail']}" for c in checks if c["hard_fail"]]
        if not reasons:
            reasons = [f"Skor akhir {score}/{MAX_SCORE} di bawah ambang kelulusan ({PASS_THRESHOLD})."]
            reasons.extend(f"{c['label']}: {c['detail']}" for c in checks if c["status"] in {"fail", "partial"})

    return {
        "passed": passed,
        "status": status,
        "score": score,
        "max_score": MAX_SCORE,
        "threshold": PASS_THRESHOLD,
        "hard_gates_passed": hard_gates_passed,
        "failed_hard_gates": failed_hard_gates,
        "passed_count": passed_count,
        "total_checks": len(checks),
        "failed_checks": failed_checks,
        "partial_checks": partial_checks,
        "fields": fields.model_dump(),
        "checks": checks,
        "reasons": reasons,
        "authenticity": "not_verified",
        "tampering": "not_assessed",
        "policy_version": POLICY_VERSION,
        "prompt_version": PROMPT_VERSION,
        "verification_signals": {
            "qr_decode": {
                "detected": bool(qr_decode.get("detected")),
                "decoded_text": qr_decode.get("decoded_text"),
                "domain": qr_decode.get("domain"),
            },
            "directory_lookup": directory_lookup or {
                "facility_status": "unverified",
                "matched_record": None,
                "qr_matches_issuer": False,
                "doctor_status": "unverified",
            },
        },
    }


def aggregate_page_decisions(page_results: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate per-page decisions for multi-page (>3) documents into one consistent verdict."""
    if not page_results:
        return build_blank_decision({})

    passed = all(bool(r.get("passed")) for r in page_results)
    status = "pass" if passed else "fail"
    score = min(int(r.get("score", 0)) for r in page_results)
    hard_gates_passed = all(bool(r.get("hard_gates_passed", False)) for r in page_results)

    checks: list[dict[str, Any]] = []
    summaries: list[dict[str, Any]] = []
    failed_pages: list[int] = []
    failed_hard_gates: list[str] = []
    text_parts: list[str] = []
    patient_names: list[str] = []
    doc_types: list[str] = []

    for idx, res in enumerate(page_results, start=1):
        fields = res.get("fields") or {}
        doc_type = fields.get("document_type") or "unknown"
        doc_types.append(doc_type)
        patient = fields.get("patient_name")
        if patient:
            patient_names.append(patient)
        page_passed = bool(res.get("passed"))
        page_score = int(res.get("score", 0))
        page_hard_ok = bool(res.get("hard_gates_passed", False))
        if not page_passed:
            failed_pages.append(idx)
        if not page_hard_ok:
            failed_hard_gates.append(f"page_{idx}")

        page_label_target = patient or doc_type
        page_reasons = res.get("reasons") or []
        detail = page_reasons[0] if page_reasons else (
            f"Halaman {idx} lulus dengan skor {page_score}/{MAX_SCORE}."
            if page_passed
            else f"Halaman {idx} tidak lulus (skor {page_score}/{MAX_SCORE})."
        )
        checks.append({
            "code": f"page_{idx}",
            "label": f"Halaman {idx} · {page_label_target}",
            "kind": "hard_gate" if not page_hard_ok else "weighted",
            "passed": page_passed,
            "status": "pass" if page_passed else "fail",
            "points": page_score,
            "max_points": MAX_SCORE,
            "hard_fail": not page_hard_ok,
            "detail": detail,
        })
        summaries.append({
            "page": idx,
            "passed": page_passed,
            "score": page_score,
            "status": res.get("status", "fail"),
            "patient_name": patient,
            "facility_name": fields.get("facility_name"),
            "doctor_name": fields.get("doctor_name"),
            "document_type": doc_type,
            "reasons": page_reasons,
        })
        page_text = (fields.get("transcribed_text") or "").strip()
        if page_text:
            text_parts.append(f"--- Halaman {idx} ---\n{page_text}")

    passed_count = sum(1 for r in page_results if r.get("passed"))
    total_pages = len(page_results)
    if passed:
        summary_msg = f"Seluruh {total_pages} halaman lulus pemeriksaan dengan skor terendah {score}/{MAX_SCORE} (ambang {PASS_THRESHOLD})."
        reasons = [summary_msg]
    else:
        failed_str = ", ".join(str(p) for p in failed_pages)
        summary_msg = f"{passed_count} dari {total_pages} halaman lulus; halaman bermasalah: {failed_str}."
        reasons = [summary_msg]
        for idx in failed_pages[:5]:
            page_summary = summaries[idx - 1]
            if page_summary["reasons"]:
                reasons.append(f"Halaman {idx}: {page_summary['reasons'][0]}")

    first_fail_type = next((s["document_type"] for s in summaries if not s["passed"] and s["document_type"]), None)
    overall_doc_type = "sick_letter" if all(dt == "sick_letter" for dt in doc_types) else (first_fail_type or doc_types[0])
    unique_patients = list(dict.fromkeys(patient_names))
    if not unique_patients:
        overall_patient = None
    elif len(unique_patients) <= 3:
        overall_patient = ", ".join(unique_patients)
    else:
        overall_patient = f"{unique_patients[0]} (+{len(unique_patients) - 1} lainnya)"

    first_fields = next((r.get("fields") for r in page_results if r.get("fields")), {}) or {}
    first_vsig = next((r.get("verification_signals") for r in page_results if r.get("verification_signals")), None)

    return {
        "passed": passed,
        "status": status,
        "score": score,
        "max_score": MAX_SCORE,
        "threshold": PASS_THRESHOLD,
        "hard_gates_passed": hard_gates_passed,
        "failed_hard_gates": failed_hard_gates,
        "passed_count": passed_count,
        "total_checks": total_pages,
        "failed_checks": [f"page_{p}" for p in failed_pages],
        "partial_checks": [],
        "fields": {
            "document_type": overall_doc_type,
            "patient_name": overall_patient,
            "facility_name": first_fields.get("facility_name"),
            "doctor_name": first_fields.get("doctor_name"),
            "transcribed_text": "\n\n".join(text_parts),
            "summary": summary_msg,
        },
        "checks": checks,
        "page_results": summaries,
        "reasons": reasons,
        "authenticity": "not_verified",
        "tampering": "not_assessed",
        "policy_version": POLICY_VERSION,
        "prompt_version": PROMPT_VERSION,
        "verification_signals": first_vsig or {
            "qr_decode": {"detected": False, "decoded_text": None, "domain": None},
            "directory_lookup": {"facility_status": "unverified", "matched_record": None, "qr_matches_issuer": False, "doctor_status": "unverified"},
        },
    }
