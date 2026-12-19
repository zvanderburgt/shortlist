import base64
import io
import zipfile

from sqlalchemy import select

from app.auth.password import COOKIE, HASHER
from app.db.models import SourceDocument
from tests.conftest import _make_client_for_user


async def test_owner_password(workspace):
    new, cfg = workspace
    cfg.auth_mode = "password"
    url = "/api/auth/login"
    value = "test-only synthetic password"
    async with new() as client:
        client.base_url = "https://test"
        assert (await client.get("/api/me")).headers["www-authenticate"] == "ShortlistPassword"
        assert (await client.post(url, json={"password": value})).status_code == 403
        client.headers["X-Shortlist-Client"] = "web"
        assert (await client.post(url, json={"password": value})).status_code == 503
        cfg.app_password_hash = base64.b64encode(HASHER.hash(value).encode()).decode()
        login = await client.post(url, json={"password": value})
        assert login.status_code == 204
        cookie = login.headers["set-cookie"]
        assert "Secure" in cookie and "HttpOnly" in cookie and "SameSite=strict" in cookie
        assert (await client.get("/api/me")).json()["auth_mode"] == "password"
        token = client.cookies[COOKIE]
        del client.headers["X-Shortlist-Client"]
        assert (await client.post("/api/auth/logout")).status_code == 403
        assert (await client.post("/api/intake/read-file")).status_code == 403
        client.headers["X-Shortlist-Client"] = "web"
        assert (await client.post("/api/auth/logout")).status_code == 204
        client.cookies.set(COOKIE, token)
        assert (await client.get("/api/me")).status_code == 401
        for _ in range(5):
            assert (await client.post(url, json={"password": "wrong"})).status_code == 401
        assert (await client.post(url, json={"password": value})).status_code == 429


def pdf(stream):
    data = b"%PDF-1.4\n"
    offsets = []
    for index, obj in enumerate(
        [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << "
            b"/Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        ],
        1,
    ):
        offsets.append(len(data))
        data += b"%d 0 obj\n" % index + obj + b"\nendobj\n"
    xref = len(data)
    data += b"xref\n0 6\n0000000000 65535 f \n"
    for offset in offsets:
        data += b"%010d 00000 n \n" % offset
    return data + b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % xref


def docx(content):
    data = io.BytesIO()
    prefix = '<w:root xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, value in [
            ("document", content),
            ("header1", "<w:p><w:t>Alex</w:t></w:p>"),
            ("footer1", "<w:p><w:t>End</w:t></w:p>"),
        ]:
            archive.writestr("word/" + name + ".xml", prefix + value + "</w:root>")
    return data.getvalue()


async def test_import_text_only(test_env):
    factory, owner, _, cfg = test_env
    url = "/api/intake/read-file"
    async with _make_client_for_user(factory, owner, cfg) as client:
        result = await client.post(
            url,
            content=docx(
                "<w:tbl><w:tc><w:p><w:t>Data</w:t><w:t>base</w:t></w:p></w:tc></w:tbl><w:txbxContent><w:p><w:t>Skills</w:t></w:p></w:txbxContent>"
            ),
        )
        assert result.json() == {"text": "Alex\nDatabase\nSkills\nEnd"}
        stream = b"BT /F1 12 Tf 340 700 Td (Right) Tj ET BT /F1 12 Tf 50 700 Td (Left) Tj ET"
        result = await client.post(url, content=pdf(stream))
        assert result.json() == {"text": "Left\nRight"}
        wrapped = pdf(
            b"BT /F1 10 Tf 45 700 Td (- Built a) Tj ET "
            b"BT /F1 9 Tf 55 689 Td (dashboard) Tj ET "
            b"BT /F1 10 Tf 45 676 Td (-) Tj ET "
            b"BT /F1 9 Tf 55 676 Td (Added reporting) Tj ET"
        )
        result = await client.post(url, content=wrapped)
        assert result.json() == {"text": "- Built a dashboard\n- Added reporting"}
        for bad in (
            pdf(b""),
            b"PK\x03\x04broken",
            b"other",
            docx("<w:t>" + "x" * 200001 + "</w:t>"),
        ):
            assert (await client.post(url, content=bad)).status_code == 422
        assert (await client.post(url, content=b"x" * (5 * 1024**2 + 1))).status_code == 413
    async with factory() as db:
        assert not await db.scalar(select(SourceDocument))
