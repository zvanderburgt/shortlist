"""Authenticated binary intake without multipart temporary files."""

import asyncio
import sys

from fastapi import APIRouter, HTTPException, Request

router = APIRouter(prefix="/api/intake", tags=["intake"])
MAX_BYTES = 5 * 1024**2


@router.post("/read-file")
async def read_file(request: Request):
    lock = request.app.state.import_lock
    if lock.locked():
        raise HTTPException(409, "Another file is being read. Try again shortly.")
    async with lock:
        data = bytearray()
        try:
            async with asyncio.timeout(60):
                async for chunk in request.stream():
                    if len(data) + len(chunk) > MAX_BYTES:
                        raise HTTPException(413, "Choose a PDF or DOCX up to 5 MiB.")
                    data.extend(chunk)
        except TimeoutError:
            raise HTTPException(408, "Upload timed out. Try again or paste text.") from None
        if not data.startswith((b"%PDF-", b"PK\x03\x04")):
            raise HTTPException(422, "Choose a PDF or DOCX, or paste resume text.")
        parser = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "app.resume.parse_file",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={"PYTHONUTF8": "1"},
        )
        try:
            output, _ = await asyncio.wait_for(parser.communicate(data), timeout=10)
        except (TimeoutError, BrokenPipeError, ConnectionResetError):
            raise HTTPException(
                422, "File too complex. Try a smaller file or paste text."
            ) from None
        finally:
            if parser.returncode is None:
                parser.kill()
                await parser.wait()
        if parser.returncode:
            raise HTTPException(
                422,
                "Could not read this file. Use an unlocked PDF (up to 30 pages) "
                "or DOCX under 200,000 characters, or paste text.",
            )
        if not output:
            raise HTTPException(
                422, "No readable text found. For a scan, use OCR first or paste text."
            )
        return {"text": output.decode()}
