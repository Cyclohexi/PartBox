"""硬件资料手册上传、在线预览、下载头、格式拦截与删除清理测试。"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote


def test_manual_upload_preview_and_delete(client, tmp_path: Path):
    pdf_bytes = b"%PDF-1.4\n% PartBox mock datasheet\n1 0 obj <<>> endobj\n%%EOF"
    filename = "STM32F103中文手册.pdf"

    # 1. 上传中文名 PDF 手册
    up = client.post(
        "/api/parts/prt_stm32/manuals",
        params={"filename": filename, "title": "STM32F103 数据手册", "uploaded_by": "usr_me"},
        content=pdf_bytes,
    )
    assert up.status_code == 201
    man = up.json()
    assert man["part_id"] == "prt_stm32"
    assert man["filename"] == filename
    assert man["title"] == "STM32F103 数据手册"
    assert man["file_size"] == len(pdf_bytes)
    assert man["uploaded_by_name"] == "队长"

    stored_files = list((tmp_path / "manuals").glob(f"{man['id']}*"))
    assert len(stored_files) == 1

    # 2. 列表中的 manual_count 同步体现
    parts = client.get("/api/parts", params={"q": "STM32F103C8T6"}).json()
    stm32 = next(p for p in parts if p["id"] == "prt_stm32")
    assert stm32["manual_count"] == 1

    # 3. 列表接口返回手册记录（队友 usr_lin 也能查看与下载）
    manuals = client.get("/api/parts/prt_stm32/manuals").json()
    assert len(manuals) == 1
    assert manuals[0]["id"] == man["id"]

    # 4. 在线预览 (inline) 与下载 (attachment) 返回正确文件内容和 UTF-8 文件名头
    inline_resp = client.get(man["url"])
    assert inline_resp.status_code == 200
    assert inline_resp.content == pdf_bytes
    assert inline_resp.headers["content-type"].startswith("application/pdf")
    assert inline_resp.headers["content-disposition"].startswith("inline;")
    assert quote(filename) in inline_resp.headers["content-disposition"]

    dl_resp = client.get(f"{man['url']}?download=1")
    assert dl_resp.status_code == 200
    assert dl_resp.headers["content-disposition"].startswith("attachment;")

    # 5. 拒绝危险后缀
    bad = client.post(
        "/api/parts/prt_stm32/manuals",
        params={"filename": "malware.exe", "uploaded_by": "usr_me"},
        content=b"MZ",
    )
    assert bad.status_code == 400

    # 6. 权限校验：非物主（usr_lin）禁止向 usr_me 的硬件上传或删除手册，只能查看与下载
    denied_up = client.post(
        "/api/parts/prt_stm32/manuals",
        params={"filename": "teammate.pdf", "uploaded_by": "usr_lin"},
        content=pdf_bytes,
    )
    assert denied_up.status_code == 403
    denied_del = client.delete(f"/api/manuals/{man['id']}", params={"actor_id": "usr_lin"})
    assert denied_del.status_code == 403
    assert stored_files[0].exists()

    # 7. 物主本人删除手册同时清理磁盘文件
    assert client.delete(f"/api/manuals/{man['id']}", params={"actor_id": "usr_me"}).status_code == 204
    assert not stored_files[0].exists()
    assert client.get("/api/parts/prt_stm32/manuals").json() == []
