import io
import json
import time
from pathlib import Path

import cv2
import pytest
import httpx
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from medika import analyze_sick_letter, check_sick_letter
from medika.analysis import PASS_THRESHOLD, POLICY_VERSION, decide
from medika.app import create_app
from medika.config import Settings
from medika.directory import EntityDirectory, LocalFacilityCache
from medika.documents import DocumentError, DocumentReader, PreparedDocument, inspect_document
from medika.provider import BaselineProvider, ProviderError, parse_json
from medika.store import Store

TEXT = """DATA SINTETIS UNTUK PENGUJIAN
Klinik Contoh Medika
Jl. Sehat No. 10, Tangerang Selatan
No. 012/SKS/XI/2026
Surat Keterangan Sakit
Nama: Pasien Contoh
Pasien memerlukan istirahat selama 3 hari.
Mulai: 2026-11-20
Sampai: 2026-11-22
Tangerang Selatan, 2026-11-20
Dokter: dr. Contoh
SIP: 123/SIP/2026
"""


def result(**overrides):
    data = {
        "document_type": "sick_letter",
        "transcribed_text": TEXT,
        "patient_name": "Pasien Contoh",
        "doctor_name": "dr. Contoh",
        "facility_name": "Klinik Contoh Medika",
        "facility_address": "Jl. Sehat No. 10, Tangerang Selatan",
        "facility_city": "Tangerang Selatan",
        "issue_city": "Tangerang Selatan",
        "stamp_text": "Klinik Contoh Medika",
        "letter_number": "012/SKS/XI/2026",
        "sip_number": "123/SIP/2026",
        "raw_issue_date": "2026-11-20",
        "raw_rest_start": "2026-11-20",
        "raw_rest_end": "2026-11-22",
        "raw_rest_days": "3 hari",
        "issue_date": "2026-11-20",
        "rest_start": "2026-11-20",
        "rest_end": "2026-11-22",
        "rest_days": 3,
        "sick_statement": "Pasien memerlukan istirahat selama 3 hari.",
        "has_signature": True,
        "has_qr_code": False,
        "has_stamp": True,
        "image_quality": "clear",
        "cropped_critical_area": False,
        "uncertainties": [],
        "summary": "Dokumen menyatakan kebutuhan istirahat.",
    }
    data.update(overrides)
    return data


def png(draw_text=True):
    image = Image.new("RGB", (600, 800), "white")
    if draw_text:
        draw = ImageDraw.Draw(image)
        draw.rectangle([40, 40, 560, 140], fill="#1e293b")
        draw.text((60, 200), "SURAT KETERANGAN SAKIT", fill="#1e293b")
    data = io.BytesIO()
    image.save(data, format="PNG")
    return data.getvalue()


def test_pass_scores_100_and_does_not_claim_authenticity():
    decision = decide(result())
    assert decision["passed"] is True
    assert decision["status"] == "pass"
    assert decision["score"] == 100
    assert decision["threshold"] == PASS_THRESHOLD
    assert decision["hard_gates_passed"] is True
    assert decision["total_checks"] == 14
    assert decision["passed_count"] == 14
    assert decision["failed_checks"] == []
    assert decision["partial_checks"] == []
    assert decision["authenticity"] == "not_verified"
    assert decision["tampering"] == "not_assessed"


@pytest.mark.parametrize("kind", ["health_letter", "visit_letter", "blank_form", "receipt", "prescription", "unknown"])
def test_non_sick_and_unknown_documents_fail_boolean(kind):
    decision = decide(result(document_type=kind))
    assert decision["passed"] is False
    assert decision["status"] == "fail"
    assert "document_type" in decision["failed_checks"]


def test_fabricated_patient_issuer_or_evidence_cannot_pass():
    d1 = decide(result(patient_name="Nama yang tidak ada"))
    assert d1["passed"] is False and "patient_name" in d1["failed_checks"]

    d2 = decide(result(sick_statement="Isi yang tidak ada dalam teks"))
    assert d2["passed"] is False and "sick_statement" in d2["failed_checks"]

    d3 = decide(result(doctor_name="dr. Palsu", facility_name="RS Fiktif"))
    assert d3["passed"] is False and "issuer_present" in d3["failed_checks"]


def test_supporting_fields_not_in_text_are_nulled():
    decision = decide(result(
        letter_number="999/PALSU/2026",
        sip_number="999/SIP-PALSU",
        facility_address="Jl. Fiktif",
        issue_city="Kota Fiktif",
    ))
    assert decision["fields"]["letter_number"] is None
    assert decision["fields"]["sip_number"] is None
    assert decision["fields"]["facility_address"] is None
    assert decision["fields"]["issue_city"] is None


def test_joined_ocr_words_are_supported_without_fuzzy_name_guessing():
    joined = TEXT.replace("Klinik Contoh Medika", "KLINIKCONTOHMEDIKA")
    decision = decide(result(transcribed_text=joined))
    assert decision["passed"] is True


def test_date_contradictions_are_checked_in_python():
    d1 = decide(result(rest_days=2))
    assert d1["passed"] is False and "date_consistency" in d1["failed_checks"]

    d2 = decide(result(rest_start="2026-11-23"))
    assert d2["passed"] is False and "date_consistency" in d2["failed_checks"]


@pytest.mark.parametrize("raw_bad", ["31 Februari 2026", "31 April 2026", "30/02/2026"])
def test_impossible_calendar_dates_fail_dates_valid(raw_bad):
    decision = decide(result(raw_rest_start=raw_bad))
    assert decision["passed"] is False
    assert "dates_valid" in decision["failed_checks"]


def test_duration_limits_1_to_7_days_and_extended_tolerance():
    assert decide(result(rest_start="2026-11-20", rest_end="2026-11-20", rest_days=1))["passed"] is True
    assert decide(result(rest_start="2026-11-20", rest_end="2026-11-26", rest_days=7))["passed"] is True

    d_zero = decide(result(rest_start="2026-11-20", rest_end="2026-11-20", rest_days=0))
    assert d_zero["passed"] is False and "dates_valid" in d_zero["failed_hard_gates"]

    d_ten = decide(result(rest_start="2026-11-20", rest_end="2026-11-29", rest_days=10))
    assert d_ten["passed"] is True
    assert d_ten["score"] == 95
    assert "duration_reasonable" in d_ten["partial_checks"]

    d_forty = decide(result(rest_start="2026-11-01", rest_end="2026-12-10", rest_days=40))
    assert d_forty["passed"] is False and "duration_reasonable" in d_forty["failed_hard_gates"]


def test_issue_date_tolerance_and_extended_window():
    assert decide(result(issue_date="2026-11-17"))["passed"] is True
    assert decide(result(issue_date="2026-11-23"))["passed"] is True

    d_five = decide(result(issue_date="2026-11-15"))
    assert d_five["passed"] is True
    assert d_five["score"] == 95
    assert "issue_date_reasonable" in d_five["partial_checks"]

    d_far = decide(result(issue_date="2026-11-10"))
    assert d_far["passed"] is False and "issue_date_reasonable" in d_far["failed_hard_gates"]


def test_weighted_authorization_and_consistency_scenarios():
    # QR-TTE + Stempel tanpa TTD basah tetap mendapat skor penuh 100 dan lulus.
    d_qr = decide(result(has_signature=False, has_qr_code=True, has_stamp=True))
    assert d_qr["passed"] is True
    assert d_qr["score"] == 100

    # Hanya stempel tanpa TTD & tanpa QR tetap lulus (83 >= 80) jika semua aspek lain lengkap & konsisten.
    d_stamp_only_clean = decide(result(has_signature=False, has_qr_code=False, has_stamp=True))
    assert d_stamp_only_clean["score"] == 83
    assert d_stamp_only_clean["passed"] is True
    assert "authorization" in d_stamp_only_clean["partial_checks"]

    # Hanya stempel + ada ketidaksesuaian/kejanggalan lain (misal durasi 10 hari -> 78 < 80) menjadi False.
    d_stamp_only_extended = decide(result(
        has_signature=False,
        has_qr_code=False,
        has_stamp=True,
        rest_start="2026-11-20",
        rest_end="2026-11-29",
        rest_days=10,
    ))
    assert d_stamp_only_extended["score"] == 78
    assert d_stamp_only_extended["passed"] is False

    # Hanya stempel + kontradiksi teks stempel vs kop -> 75 < 80 -> False.
    d_stamp_mismatch = decide(result(
        has_signature=False,
        has_qr_code=False,
        has_stamp=True,
        stamp_text="RS Lain Tidak Nyambung",
    ))
    assert d_stamp_mismatch["score"] == 75
    assert d_stamp_mismatch["passed"] is False
    assert "issuer_consistency" in d_stamp_mismatch["failed_checks"]

    # Tanpa TTD, tanpa QR, dan tanpa stempel selalu False (skor maksimal 65 < 80).
    d_none = decide(result(has_signature=False, has_qr_code=False, has_stamp=False))
    assert d_none["score"] == 65
    assert d_none["passed"] is False
    assert "authorization" in d_none["failed_checks"]

    # Kontradiksi kota terbit vs kota faskes memotong skor konsistensi.
    d_city_mismatch = decide(result(issue_city="Bandung", transcribed_text=TEXT + "\nBandung, 2026-11-20"))
    assert d_city_mismatch["score"] == 92
    assert "issuer_consistency" in d_city_mismatch["failed_checks"]


@pytest.mark.parametrize("overrides", [
    {"image_quality": "blurry"},
    {"image_quality": "dark_or_glare"},
    {"image_quality": "cropped"},
    {"cropped_critical_area": True},
])
def test_poor_image_quality_or_cropped_area_fails(overrides):
    decision = decide(result(**overrides))
    assert decision["passed"] is False
    assert "image_readable" in decision["failed_checks"]


@pytest.mark.parametrize("bad", [True, "3", -1])
def test_invalid_duration_type_is_not_silently_coerced(bad):
    with pytest.raises(ProviderError):
        decide(result(rest_days=bad))


def test_model_json_is_strict_and_no_arbitrary_code_is_executed():
    assert parse_json('```json\n{"ok": true}\n```') == {"ok": True}
    with pytest.raises(ProviderError):
        parse_json("__import__('os').system('anything')")
    with pytest.raises(ProviderError):
        parse_json("[]")


def test_provider_has_no_url_key_or_secret_in_browser_metadata():
    provider = BaselineProvider(Settings(base_url="https://example.invalid/v1", api_key="private-test-key", model="qwen-38"))
    public = json.dumps(provider.public())
    assert "example.invalid" not in public and "private-test-key" not in public
    assert provider.public()["mode"] == "vision_llm"


def test_document_reader_prepares_images_and_detects_blank():
    reader = DocumentReader()
    settings = Settings()
    raw_doc = png(draw_text=True)
    doc = inspect_document(raw_doc, settings)
    prepared = reader.read(raw_doc, doc)
    assert prepared.method == "image_vision"
    assert len(prepared.images) == 1
    assert prepared.images[0].startswith("data:image/jpeg;base64,")
    assert prepared.signals["is_blank"] is False

    blank_raw = png(draw_text=False)
    blank_doc = inspect_document(blank_raw, settings)
    blank_prepared = reader.read(blank_raw, blank_doc)
    assert blank_prepared.signals["is_blank"] is True


class FakeProvider:
    model = "qwen-38"

    def public(self):
        return {"ready": True, "configured": True, "model": self.model, "provider": "Qwen", "mode": "vision_llm", "prompt_version": "test"}

    def check(self):
        return self.public()

    def analyze(self, images):
        assert isinstance(images, list) and len(images) >= 1
        return result(), {"model_ms": 1, "input_tokens": 20, "output_tokens": 20, "pages_sent": len(images)}


class FakeReader:
    def read(self, data, document):
        return PreparedDocument(
            images=["data:image/jpeg;base64,ZmFrZQ=="],
            method="synthetic_vision_reader",
            signals={"pages": 1, "ink_ratio": 0.05, "mean_luma": 240.0, "is_blank": False, "right_angle_suspected": False, "dark_suspected": False},
            preprocess_ms=1,
        )


@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(runtime=tmp_path, model="qwen-38"), provider=FakeProvider(), reader=FakeReader())
    with TestClient(app) as client:
        yield client


HEADERS = {"X-Medika-Request": "dashboard"}


def upload_and_wait(client, filename="test.png"):
    response = client.post("/api/runs", files={"file": (filename, png(), "image/png")}, headers=HEADERS)
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    for _ in range(100):
        run = client.get("/api/runs/" + run_id).json()
        if run["state"] not in {"queued", "running"}:
            return run
        time.sleep(.01)
    pytest.fail("Test job did not finish")


def test_upload_review_export_and_delete(client):
    run = upload_and_wait(client, "../../contoh.png")
    assert run["filename"] == "contoh.png"
    assert run["state"] == "completed" and run["result"]["passed"] is True
    assert run["result"]["score"] == 100
    assert run["result"]["passed_count"] == 14
    assert "storage_name" not in run
    assert client.get("/api/runs/" + run["id"] + "/file").status_code == 200
    response = client.put("/api/runs/" + run["id"] + "/review", json={"label": "needs_review", "note": "Catatan uji"}, headers=HEADERS)
    assert response.status_code == 200 and response.json()["label"] == "needs_review"
    export = client.get("/api/export").json()
    assert "ocr_text" not in export["runs"][0] and "storage_name" not in export["runs"][0]
    assert export["runs"][0]["model"] == "qwen-38"
    assert client.delete("/api/runs/" + run["id"], headers=HEADERS).status_code == 200
    assert client.get("/api/runs/" + run["id"]).status_code == 404
    assert client.get("/api/runs").json() == {"runs": []}


def test_forged_extension_does_not_pass_content_validation(client):
    response = client.post("/api/runs", files={"file": ("letter.png", b"this is not a picture", "image/png")}, headers=HEADERS)
    assert response.status_code == 422


def test_cross_site_and_unmarked_mutations_are_rejected(client):
    assert client.post("/api/provider/check").status_code == 403
    assert client.post("/api/provider/check", headers={**HEADERS, "Origin": "https://other.invalid"}).status_code == 403


def test_blank_document_is_not_sent_to_model(tmp_path):
    class BlankReader:
        def read(self, data, document):
            return PreparedDocument(
                images=["data:image/jpeg;base64,ZmFrZQ=="],
                method="image_vision",
                signals={"is_blank": True, "ink_ratio": 0.0},
                preprocess_ms=1,
            )

    class NeverCall(FakeProvider):
        def analyze(self, images):
            raise AssertionError("Model should not run on blank input")

    app = create_app(Settings(runtime=tmp_path), provider=NeverCall(), reader=BlankReader())
    with TestClient(app) as c:
        run = upload_and_wait(c)
    assert run["state"] == "completed"
    assert run["result"]["passed"] is False
    assert run["result"]["status"] == "fail"
    assert run["metrics"]["model_called"] is False


def test_provider_failure_is_not_a_document_rejection(tmp_path):
    class Broken(FakeProvider):
        def analyze(self, images):
            raise ProviderError("Layanan model belum dapat dihubungi.")

    app = create_app(Settings(runtime=tmp_path), provider=Broken(), reader=FakeReader())
    with TestClient(app) as c:
        run = upload_and_wait(c)
    assert run["state"] == "failed" and run["result"] is None


@pytest.mark.parametrize("recover", [True, False])
def test_real_provider_truncation_recovery_through_upload_api(tmp_path, monkeypatch, recover):
    provider = BaselineProvider(Settings(model="qwen-38"))
    provider.last_verified = time.time()
    attempts = []

    def model_response(method, route, **kwargs):
        attempts.append(kwargs["json"]["max_tokens"])
        complete = recover and len(attempts) == 2
        return httpx.Response(200, json={"choices": [{
            "finish_reason": "stop" if complete else "length",
            "message": {"content": json.dumps(result()) if complete else '{"document_type":'},
        }]})

    monkeypatch.setattr(provider, "_request", model_response)
    app = create_app(Settings(runtime=tmp_path), provider=provider, reader=FakeReader())
    with TestClient(app) as c:
        run = upload_and_wait(c)
    assert attempts == [8192, 16384]
    if recover:
        assert run["state"] == "completed"
        assert run["ocr_text"] == TEXT
        assert run["result"]["passed"] is True and run["result"]["score"] == 100
    else:
        assert run["state"] == "failed" and run["result"] is None
        assert "terpotong" in run["error"]


def test_ui_and_assets_are_served_with_private_headers(client):
    response = client.get("/")
    assert response.status_code == 200 and "Rehat" in response.text
    assert '<html lang="en">' in response.text
    assert response.headers["cache-control"] == "no-store"
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/.env").status_code == 404
    health = client.get("/api/health").json()
    assert health["provider"]["model"] == "qwen-38"
    assert health["policy_version"] == "medika-decision-v4"
    assert health["max_pages"] is None
    assert "directory" in health and health["directory"]["snapshot_records"] == 0


def test_atomic_store_survives_restart_and_marks_interrupted_jobs(tmp_path):
    store = Store(tmp_path)
    record = {"id": "MDK-ABCDEF", "filename": "contoh.png", "mime": "image/png", "size": 123,
              "pages": 1, "created_at": "2026-11-27T00:00:00+00:00", "state": "queued", "stage": "queued", "storage_name": "MDK-ABCDEF.png"}
    store.create(record)
    restarted = Store(tmp_path)
    assert restarted.get("MDK-ABCDEF")["state"] == "failed"
    assert "dimulai ulang" in restarted.get("MDK-ABCDEF")["error"]
    restarted.update("MDK-ABCDEF", state="completed", result=json.dumps({"status": "pass"}), label="pass")
    again = Store(tmp_path)
    assert again.get("MDK-ABCDEF")["label"] == "pass"
    assert again.get("MDK-ABCDEF")["result"]["status"] == "pass"
    assert not list((tmp_path / "records").glob(".pending-*"))


def test_public_check_sick_letter_boolean_api(tmp_path):
    sample_path = tmp_path / "surat.png"
    sample_path.write_bytes(png(draw_text=True))
    blank_path = tmp_path / "blank.png"
    blank_path.write_bytes(png(draw_text=False))

    class PassProvider(FakeProvider):
        pass

    class StampOnlyProvider(FakeProvider):
        def analyze(self, images):
            return result(has_signature=False, has_qr_code=False, has_stamp=True), {"model_ms": 1}

    class ReceiptProvider(FakeProvider):
        def analyze(self, images):
            return result(document_type="receipt"), {"model_ms": 1}

    class BrokenProvider(FakeProvider):
        def analyze(self, images):
            raise ProviderError("Layanan model belum dapat dihubungi.")

    assert check_sick_letter(sample_path, provider=PassProvider()) is True
    assert check_sick_letter(sample_path, provider=StampOnlyProvider()) is True
    assert check_sick_letter(sample_path, provider=ReceiptProvider()) is False
    assert check_sick_letter(blank_path, provider=BrokenProvider()) is False

    detailed = analyze_sick_letter(sample_path, provider=StampOnlyProvider())
    assert detailed["passed"] is True and detailed["score"] == 83

    with pytest.raises(DocumentError):
        check_sick_letter(tmp_path / "tidak_ada.png", provider=PassProvider())

    with pytest.raises(ProviderError):
        check_sick_letter(sample_path, provider=BrokenProvider())


def png_with_qr(qr_payload: str) -> bytes:
    encoder = cv2.QRCodeEncoder.create()
    qr_gray = encoder.encode(qr_payload)
    qr_big = cv2.resize(qr_gray, (180, 180), interpolation=cv2.INTER_NEAREST)
    qr_pil = Image.fromarray(qr_big).convert("RGB")
    canvas = Image.new("RGB", (700, 900), "white")
    draw = ImageDraw.Draw(canvas)
    draw.text((40, 40), "RS SYARIF HIDAYATULLAH", fill="#0f172a")
    canvas.paste(qr_pil, (460, 650))
    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue()


def test_local_qr_decoder_extracts_payload_and_domain():
    raw_doc = png_with_qr("https://verifikasi.rssyarifhidayatullah.example/sks/001")
    settings = Settings()
    doc = inspect_document(raw_doc, settings)
    prepared = DocumentReader().read(raw_doc, doc)
    qr = prepared.signals["qr_decode"]
    assert qr["detected"] is True
    assert qr["decoded_text"] == "https://verifikasi.rssyarifhidayatullah.example/sks/001"
    assert qr["domain"] == "verifikasi.rssyarifhidayatullah.example"


def test_facility_cache_atomic_sync_threshold_and_ttl(tmp_path):
    cache = LocalFacilityCache(tmp_path, ttl_days=30)
    csv_good = "nama,wilayah,provinsi,alamat,kode_rs,tipe\nRS Syarif Hidayatullah,Kota Tangerang Selatan,Banten,Jl. Ir H. Juanda,3674011,RSU\nRSUD Tangerang,Kota Tangerang,Banten,Jl. Jend A Yani,3671011,RSUD\n"
    summary = cache.sync_snapshot(["https://mock.local/rs.csv"], min_records=2, fetcher=lambda _u: csv_good)
    assert summary["record_count"] == 2
    assert cache.stats()["snapshot_records"] == 2

    # Reject bad/short sync payloads without overwriting the valid snapshot.
    with pytest.raises(ValueError):
        cache.sync_snapshot(["https://mock.local/bad.csv"], min_records=50, fetcher=lambda _u: "nama,wilayah\nSatu,Jakarta\n")
    assert cache.stats()["snapshot_records"] == 2

    # Reload from disk preserves snapshot; live entries honor TTL.
    reloaded = LocalFacilityCache(tmp_path, ttl_days=30)
    assert reloaded.stats()["snapshot_records"] == 2
    reloaded.save_live_entry("Klinik Baru Sehat", "Depok", {
        "official_name": "Klinik Baru Sehat",
        "facility_type": "Klinik",
        "city": "Kota Depok",
        "province": "Jawa Barat",
        "address": "Jl. Margonda",
        "facility_code": "123",
        "source": "live_places_cache",
    })
    assert reloaded.stats()["live_cache_records"] == 1
    assert reloaded.lookup("Klinik Baru Sehat", "Depok")


def test_adaptive_entity_directory_and_decision_v4(tmp_path):
    assert POLICY_VERSION == "medika-decision-v4"
    cache = LocalFacilityCache(tmp_path)
    cache.save_snapshot([
        {
            "official_name": "RS Syarif Hidayatullah",
            "facility_type": "RSU",
            "city": "Kota Tangerang Selatan",
            "province": "Banten",
            "address": "Jl. Ir H. Juanda No. 95",
            "facility_code": "3674011",
            "source": "kemkes_auto_sync",
        },
        {
            "official_name": "Klinik Contoh Medika",
            "facility_type": "Klinik",
            "city": "Kota Tangerang Selatan",
            "province": "Banten",
            "address": "Jl. Sehat No. 10",
            "facility_code": "3674999",
            "source": "kemkes_auto_sync",
        },
    ])

    live_calls: list[tuple[str, str | None]] = []

    class MockLiveAdapter:
        def lookup(self, facility_name, city=None):
            live_calls.append((facility_name, city))
            if "Melati" in facility_name:
                return {
                    "official_name": "Klinik Pratama Melati",
                    "facility_type": "Klinik",
                    "city": "Kota Depok",
                    "province": "Jawa Barat",
                    "address": "Depok",
                    "facility_code": "999",
                    "source": "live_places_cache",
                }
            return None

    directory = EntityDirectory(Settings(runtime=tmp_path, live_directory=True), cache=cache, live_adapter=MockLiveAdapter())

    # 1. Matched facility + city in snapshot helps stamp-only letter pass cleanly.
    stamp_only = result(
        has_signature=False,
        has_qr_code=False,
        has_stamp=True,
        stamp_text=None,
        issue_city=None,
    )
    dir_match = directory.verify(stamp_only)
    assert dir_match["facility_status"] == "matched"
    d_match = decide(stamp_only, {"directory_lookup": dir_match})
    assert d_match["passed"] is True and d_match["score"] == 83

    # 2. City mismatch penalizes issuer_consistency -> stamp-only letter drops below 80 -> False.
    wrong_city = result(
        has_signature=False,
        has_qr_code=False,
        has_stamp=True,
        facility_name="RS Syarif Hidayatullah",
        facility_city="Surabaya",
        issue_city="Surabaya",
        facility_address="Jl. Contoh Surabaya",
        stamp_text="RS Syarif Hidayatullah",
        transcribed_text=TEXT.replace("Klinik Contoh Medika", "RS Syarif Hidayatullah").replace("Tangerang Selatan", "Surabaya"),
    )
    dir_mismatch = directory.verify(wrong_city)
    assert dir_mismatch["facility_status"] == "city_mismatch"
    d_mismatch = decide(wrong_city, {"directory_lookup": dir_mismatch})
    assert d_mismatch["passed"] is False and "issuer_consistency" in d_mismatch["failed_checks"]

    # 3. Cache miss triggers privacy-safe live fallback (only facility_name + city), caches result for reuse.
    new_clinic = result(
        facility_name="Klinik Pratama Melati",
        facility_city="Depok",
        issue_city="Depok",
        facility_address="Jl. Margonda, Depok",
        stamp_text="Klinik Pratama Melati",
        transcribed_text=TEXT.replace("Klinik Contoh Medika", "Klinik Pratama Melati").replace("Tangerang Selatan", "Depok"),
    )
    dir_live_1 = directory.verify(new_clinic)
    dir_live_2 = directory.verify(new_clinic)
    assert dir_live_1["facility_status"] == "matched_live"
    assert dir_live_2["facility_status"] == "matched_live"
    assert live_calls == [("Klinik Pratama Melati", "Depok")]  # Cached on second call; no patient data sent.

    # 4. Unknown clinic (not in snapshot or live) stays neutral when signature + stamp are present -> True.
    unknown_clinic = result(
        facility_name="Klinik Mandiri Harapan Baru",
        facility_city="Bogor",
        issue_city="Bogor",
        facility_address="Jl. Pajajaran, Bogor",
        stamp_text="Klinik Mandiri Harapan Baru",
        transcribed_text=TEXT.replace("Klinik Contoh Medika", "Klinik Mandiri Harapan Baru").replace("Tangerang Selatan", "Bogor"),
    )
    dir_unknown = directory.verify(unknown_clinic)
    assert dir_unknown["facility_status"] == "unverified"
    assert decide(unknown_clinic, {"directory_lookup": dir_unknown})["passed"] is True

    # 5. End-to-end check_sick_letter uses QR decode + EntityDirectory.
    qr_path = tmp_path / "qr_surat.png"
    qr_path.write_bytes(png_with_qr("https://verifikasi.rssyarifhidayatullah.example/sks/123"))

    class QrLetterProvider(FakeProvider):
        def analyze(self, images):
            return result(
                has_signature=False,
                has_qr_code=True,
                has_stamp=True,
                facility_name="RS Syarif Hidayatullah",
                stamp_text="RS Syarif Hidayatullah",
                transcribed_text=TEXT.replace("Klinik Contoh Medika", "RS Syarif Hidayatullah"),
            ), {"model_ms": 1}

    assert check_sick_letter(qr_path, settings=Settings(runtime=tmp_path), provider=QrLetterProvider(), directory=directory) is True


def _sample_pil_image(fill="#1e293b") -> Image.Image:
    image = Image.new("RGB", (400, 500), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle([20, 20, 380, 90], fill=fill)
    draw.text((30, 140), "SURAT KETERANGAN SAKIT", fill=fill)
    return image


@pytest.mark.parametrize("pil_fmt,expected_mime,expected_ext", [
    ("WEBP", "image/webp", ".webp"),
    ("BMP", "image/bmp", ".bmp"),
    ("TIFF", "image/tiff", ".tif"),
    ("GIF", "image/gif", ".gif"),
    ("HEIF", "image/heic", ".heic"),
])
def test_extended_image_formats_are_accepted_and_prepared(pil_fmt, expected_mime, expected_ext):
    buf = io.BytesIO()
    _sample_pil_image().save(buf, format=pil_fmt)
    raw_bytes = buf.getvalue()
    settings = Settings()
    doc = inspect_document(raw_bytes, settings)
    assert doc.mime == expected_mime
    assert doc.extension == expected_ext
    assert doc.pages == 1
    prepared = DocumentReader().read(raw_bytes, doc)
    assert len(prepared.images) == 1
    assert prepared.images[0].startswith("data:image/jpeg;base64,")
    assert prepared.signals["is_blank"] is False


def test_animated_gif_is_rejected_while_multipage_tiff_is_supported():
    anim_buf = io.BytesIO()
    f1 = _sample_pil_image("#1e293b")
    f2 = _sample_pil_image("#0f766e")
    f1.save(anim_buf, format="GIF", save_all=True, append_images=[f2], duration=100, loop=0)
    with pytest.raises(DocumentError):
        inspect_document(anim_buf.getvalue(), Settings())

    tiff_buf = io.BytesIO()
    f1.save(tiff_buf, format="TIFF", save_all=True, append_images=[f2])
    tiff_bytes = tiff_buf.getvalue()
    doc = inspect_document(tiff_bytes, Settings())
    assert doc.mime == "image/tiff" and doc.pages == 2
    prepared = DocumentReader().read(tiff_bytes, doc)
    assert prepared.method == "tiff_multipage_vision"
    assert len(prepared.images) == 2


def test_multipage_pdf_over_3_pages_is_evaluated_per_page(tmp_path):
    pages = [_sample_pil_image() for _ in range(5)]
    pdf_path = tmp_path / "lima_halaman.pdf"
    pages[0].save(pdf_path, format="PDF", save_all=True, append_images=pages[1:])

    settings = Settings(runtime=tmp_path)
    doc = inspect_document(pdf_path.read_bytes(), settings)
    assert doc.mime == "application/pdf" and doc.pages == 5

    class AllPassPerPageProvider(FakeProvider):
        def __init__(self):
            self.calls = 0

        def analyze(self, images):
            assert len(images) == 1
            self.calls += 1
            return result(patient_name="Pasien Contoh"), {"model_ms": 2, "input_tokens": 10, "output_tokens": 10, "pages_sent": 1}

    p_all = AllPassPerPageProvider()
    res_all = analyze_sick_letter(pdf_path, settings=settings, provider=p_all)
    assert p_all.calls == 5
    assert res_all["passed"] is True
    assert res_all["score"] == 100
    assert len(res_all["page_results"]) == 5
    assert res_all["total_checks"] == 5 and res_all["passed_count"] == 5

    class OneInvalidPerPageProvider(FakeProvider):
        def __init__(self):
            self.calls = 0

        def analyze(self, images):
            self.calls += 1
            if self.calls == 4:
                return result(document_type="receipt"), {"model_ms": 2, "input_tokens": 10, "output_tokens": 10, "pages_sent": 1}
            return result(), {"model_ms": 2, "input_tokens": 10, "output_tokens": 10, "pages_sent": 1}

    p_fail = OneInvalidPerPageProvider()
    res_fail = analyze_sick_letter(pdf_path, settings=settings, provider=p_fail)
    assert p_fail.calls == 5
    assert res_fail["passed"] is False
    assert res_fail["failed_checks"] == ["page_4"]
    assert res_fail["passed_count"] == 4
    assert check_sick_letter(pdf_path, settings=settings, provider=OneInvalidPerPageProvider()) is False
