import sqlite3
from pathlib import Path

from utils.labels_vi import vi_label
from utils.db import connect as db_connect

BASE_DIR = Path(__file__).resolve().parents[2]


def _rows(query: str, params=()):
    with db_connect() as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(query, params).fetchall()


def db_rows(limit: int = 8, labels=None):
    """Log mới nhất. ``labels`` (danh sách giá trị ``loai_vi_pham``, xem ``label_variants``) chỉ
    giữ các loại vi phạm thuộc loại phòng đang chọn.

    Lọc theo nhãn, không theo cột ``session``: lỗi dùng chung (ngủ gật, ăn uống, rời vị trí)
    tồn tại ở cả hai loại phòng nên phải hiện ở cả hai; lỗi chỉ có ở phòng thi thì không hiện
    ở phòng thường.
    """
    labels = list(labels) if labels else []
    session_filter = (
        f"WHERE v.loai_vi_pham IN ({','.join('?' * len(labels))})" if labels else ""
    )
    params = (*labels, limit)
    query = f"""
        SELECT v.id, v.loai_vi_pham, v.thoi_gian, v.image_path,
               v.confidence, v.review_status, c.vi_tri_goc,
               r.ten_phong, b.ten_toa
        FROM Violation_Logs AS v
        LEFT JOIN Cameras AS c ON c.id = v.camera_id
        LEFT JOIN Rooms AS r ON r.id = c.room_id
        LEFT JOIN Buildings AS b ON b.id = r.building_id
        {session_filter}
        ORDER BY datetime(v.thoi_gian) DESC, v.id DESC
        LIMIT ?
    """
    with db_connect() as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(query, params).fetchall()


def get_violation_logs(
    *,
    limit: int | None = None,
    building_id: int | None = None,
    room_id: int | None = None,
    violation_type: str | list[str] | tuple[str, ...] | None = None,
    review_status: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
):
    query = """
        SELECT
            v.id, v.camera_id, v.loai_vi_pham, v.thoi_gian,
            v.image_path, v.confidence, v.is_confirmed,
            v.review_status, v.session AS session,
            c.vi_tri_goc, c.status AS camera_status,
            r.id AS room_id, r.ten_phong,
            b.id AS building_id, b.ten_toa
        FROM Violation_Logs v
        LEFT JOIN Cameras c ON c.id = v.camera_id
        LEFT JOIN Rooms r ON r.id = c.room_id
        LEFT JOIN Buildings b ON b.id = r.building_id
        WHERE 1 = 1
    """
    params = []

    if building_id is not None:
        query += " AND b.id = ?"
        params.append(building_id)
    if room_id is not None:
        query += " AND r.id = ?"
        params.append(room_id)
    if violation_type is not None:
        values = [violation_type] if isinstance(violation_type, str) else list(violation_type)
        query += f" AND v.loai_vi_pham IN ({','.join('?' * len(values))})"
        params.extend(values)
    if review_status is not None:
        query += " AND COALESCE(v.review_status, 'pending') = ?"
        params.append(review_status)
    if start_date is not None:
        query += " AND date(v.thoi_gian) >= date(?)"
        params.append(start_date)
    if end_date is not None:
        query += " AND date(v.thoi_gian) <= date(?)"
        params.append(end_date)

    query += " ORDER BY datetime(v.thoi_gian) DESC, v.id DESC"

    if limit is not None:
        query += " LIMIT ?"
        params.append(limit)

    return _rows(query, params)


def get_violation_report_kpis(
    session: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict:

    conditions = ["v.review_status = 'confirmed'"]
    params = []

    if start_date:
        conditions.append("date(v.thoi_gian) >= date(?)")
        params.append(start_date)

    if end_date:
        conditions.append("date(v.thoi_gian) <= date(?)")
        params.append(end_date)

    if session:
        conditions.append("v.session = ?")
        params.append(session)

    query = f"""
        WITH filtered_logs AS (
            SELECT v.loai_vi_pham
            FROM Violation_Logs v
            WHERE {" AND ".join(conditions)}
        ),
        total AS (
            SELECT COUNT(*) AS total_violations
            FROM filtered_logs
        ),
        most_common AS (
            SELECT
                loai_vi_pham
            FROM filtered_logs
            GROUP BY loai_vi_pham
            ORDER BY COUNT(*) DESC, loai_vi_pham ASC
            LIMIT 1
        )
        SELECT
            total.total_violations,
            most_common.loai_vi_pham
        FROM total
        LEFT JOIN most_common ON 1 = 1
    """

    with db_connect() as conn:
        row = conn.execute(query, params).fetchone()

    return {
        "confirmed": int(row[0] or 0),
        "loai_vi_pham": vi_label(str(row[1] or "—"))
    }

def count_pending_violations(labels=None) -> int:
    """Đếm vi phạm chưa xử lý (nếu có ``labels`` thì chỉ tính các loại vi phạm đó)."""
    labels = list(labels) if labels else []
    query = "SELECT COUNT(*) FROM Violation_Logs WHERE COALESCE(review_status, 'pending') = ?"
    if labels:
        query += f" AND loai_vi_pham IN ({','.join('?' * len(labels))})"
    with db_connect() as conn:
        row = conn.execute(query, ("pending", *labels)).fetchone()
    return int(row[0] or 0)


def get_report_table(
    start_date: str | None = None,
    end_date: str | None = None,
):
    conditions = ["1 = 1"]
    params = []

    if start_date:
        conditions.append("date(v.thoi_gian) >= date(?)")
        params.append(start_date)
    if end_date:
        conditions.append("date(v.thoi_gian) <= date(?)")
        params.append(end_date)

    query = f"""
        SELECT
            date(v.thoi_gian) AS date,
            b.ten_toa AS building,
            r.ten_phong AS room,
            v.session AS session,
            COUNT(*) AS total_violations,
            SUM(CASE WHEN COALESCE(v.review_status, 'pending') = 'confirmed'
                     THEN 1 ELSE 0 END) AS confirmed,
            SUM(CASE WHEN COALESCE(v.review_status, 'pending') = 'wrong'
                     THEN 1 ELSE 0 END) AS wrong,
            SUM(CASE WHEN COALESCE(v.review_status, 'pending') = 'pending'
                     THEN 1 ELSE 0 END) AS pending
        FROM Violation_Logs v
        LEFT JOIN Cameras c ON c.id = v.camera_id
        LEFT JOIN Rooms r ON r.id = c.room_id
        LEFT JOIN Buildings b ON b.id = r.building_id
        WHERE {" AND ".join(conditions)}
        GROUP BY date(v.thoi_gian), b.ten_toa, r.ten_phong, v.session
        ORDER BY date(v.thoi_gian) DESC, b.ten_toa, r.ten_phong
    """

    with db_connect() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(query, params).fetchall()

    return [dict(row) for row in rows]


def get_violation_type_distribution(
    start_date: str | None = None,
    end_date: str | None = None,
    *,
    session: str | None = None,
    review_status: str | None = None,
):
    conditions = ["1 = 1"]
    params = []

    if start_date:
        conditions.append("DATE(thoi_gian) >= DATE(?)")
        params.append(start_date)
    if end_date:
        conditions.append("DATE(thoi_gian) <= DATE(?)")
        params.append(end_date)

    if session is not None:
        if session not in {"exam", "study"}:
            raise ValueError("session phải là 'exam', 'study' hoặc None")
        conditions.append("session = ?")
        params.append(session)

    if review_status is not None:
        if review_status not in {"pending", "confirmed", "wrong"}:
            raise ValueError("review_status không hợp lệ")
        conditions.append("COALESCE(review_status, 'pending') = ?")
        params.append(review_status)

    query = f"""
        SELECT loai_vi_pham, COUNT(*) AS total
        FROM Violation_Logs
        WHERE {" AND ".join(conditions)}
        GROUP BY loai_vi_pham
        ORDER BY total DESC, loai_vi_pham
    """

    with db_connect() as conn:
        cursor = conn.cursor()
        cursor.execute(query, params)
        rows = cursor.fetchall()

    # Gộp theo tên tiếng Việt (log cũ có thể dùng hai tên tiếng Anh cho cùng một lỗi).
    merged: dict[str, int] = {}
    for raw_type, total in rows:
        name = vi_label(raw_type)
        merged[name] = merged.get(name, 0) + int(total or 0)
    return [
        {"type": name, "total": total}
        for name, total in sorted(merged.items(), key=lambda item: (-item[1], item[0]))
    ]


def get_violation_trend(
    start_date: str,
    end_date: str,
    *,
    group_by: str = "day",
) -> list[dict]:
    """Lấy tổng số log vi phạm theo ngày hoặc theo tháng trong khoảng đã chọn."""
    if group_by == "month":
        date_expression = "strftime('%Y-%m', v.thoi_gian)"
    else:
        date_expression = "date(v.thoi_gian)"

    query = f"""
        SELECT {date_expression} AS period, COUNT(*) AS total
        FROM Violation_Logs v
        WHERE date(v.thoi_gian) >= date(?)
          AND date(v.thoi_gian) <= date(?)
        GROUP BY period
        ORDER BY period
    """

    with db_connect() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(query, (start_date, end_date)).fetchall()

    return [
        {"period": row["period"], "total": int(row["total"] or 0)}
        for row in rows
    ]
