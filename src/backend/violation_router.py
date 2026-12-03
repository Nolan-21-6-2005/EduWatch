import json
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
import src.services.violation_log_services as vls
from src.database_query.violation_logs import count_pending_violations, db_rows
from src.services import live_events
from utils.config import SESSION_LABELS, SESSION_MAP
from utils.labels_vi import label_variants
from utils.db import connect as db_connect

router = APIRouter()

SESSIONS = frozenset(SESSION_MAP.values())  # {"exam", "study"}


def _session_or_none(session: str | None) -> str | None:
    """Chỉ nhận exam/study; giá trị khác (hoặc thiếu) nghĩa là không lọc theo loại phòng."""
    return session if session in SESSIONS else None


def _labels_for(session: str | None):
    """Các giá trị loai_vi_pham thuộc loại phòng (study: 3 lỗi dùng chung; exam: cả 8 lỗi)."""
    session = _session_or_none(session)
    return label_variants(SESSION_LABELS[session]) if session else None

BASE_DIR = Path(__file__).resolve().parents[2]
ASSET_DIR = BASE_DIR / "view" / "asset"
STYLE_DIR = BASE_DIR / "view" / "style"

@router.get("/violations", response_model=list[dict])
def get_violations(limit: int = 100, session: str | None = None):
    """Trả nhật ký thật từ SQLite cho các client cần JSON (lọc theo exam/study nếu có)."""
    limit = max(1, min(limit, 500))
    return vls.payload(db_rows(limit, _labels_for(session)))


@router.get("/violations/live")
def violations_live(session: str | None = None, since: int | None = None, limit: int = 8):
    """Dữ liệu cho panel thời gian thực.

    Nếu ``since`` bằng phiên bản hiện tại thì chưa có gì mới: trả ngay, không truy vấn DB.
    Đọc phiên bản TRƯỚC khi truy vấn để không bỏ lỡ log được ghi giữa hai bước.
    """
    current = live_events.version()
    if since is not None and since == current:
        return {"changed": False, "version": current}
    labels = _labels_for(session)
    limit = max(1, min(limit, 50))
    return {
        "changed": True,
        "version": current,
        "pending": count_pending_violations(labels),
        "rows": vls.payload(db_rows(limit, labels), inline_images=False),
    }


@router.get("/violations/panel", response_class=HTMLResponse)
def violation_panel(session: str | None = None):
    """session=study: chỉ 3 lỗi dùng chung; session=exam: cả 8 lỗi (log lỗi dùng chung hiện ở cả hai)."""
    labels = _labels_for(session)
    session = _session_or_none(session)
    template = (ASSET_DIR / "violation_panel.html").read_text(encoding="utf-8")
    script = (ASSET_DIR / "violation_panel.js").read_text(encoding="utf-8")
    css = (STYLE_DIR / "violation.css").read_text(encoding="utf-8")
    data = json.dumps(vls.payload(db_rows(8, labels), inline_images=False), ensure_ascii=False).replace("</", "<\\/")

    page = (
        template
        .replace("__VIOLATION_CSS__", css)
        .replace("__VIOLATION_DATA__", data)
        .replace("__PENDING_COUNT__", str(count_pending_violations(labels)))
        .replace("__API_BASE__", "")  # cùng origin với trang: dùng đường dẫn tương đối
        .replace("__PANEL_SESSION__", session or "")
        .replace("__PANEL_VERSION__", str(live_events.version()))
        .replace("__VIOLATION_JS__", script)
    )
    return HTMLResponse(page)


@router.post("/violations/{violation_id}/review")
def review_violation(violation_id: int, payload: dict):
    status = payload.get("status")
    if status not in {"confirmed", "wrong", "pending"}:
        raise HTTPException(status_code=400, detail="Trạng thái không hợp lệ")

    with db_connect() as conn:
        cursor = conn.execute(
            """
            UPDATE Violation_Logs
            SET review_status = ?,
                is_confirmed = ?
            WHERE id = ?
            """,
            (status, 1 if status == "confirmed" else 0, violation_id),
        )
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Không tìm thấy vi phạm")

    live_events.notify()  # mọi panel đang mở cập nhật trạng thái ngay
    return {"status": status, "id": violation_id}
