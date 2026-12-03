"""Danh mục Tòa nhà / Phòng học lấy từ CSDL cho các trang biên bản và báo cáo sự cố.

- ``load_place_catalog()``: toàn bộ "Tòa nhà / Phòng học" trong bảng Buildings + Rooms. Dùng làm
  danh sách của bộ lọc (kể cả tòa nhà/phòng đã ngừng hoạt động, vì lịch sử vẫn có thể thuộc về chúng).
- ``match_place()``: gắn một báo cáo (tòa nhà + phòng do người dùng nhập, có thể viết khác nhau như
  "Giảng đường Nguyễn Đăng" / "Nguyễn Đăng") với một mục trong danh mục. Ưu tiên khớp theo mã phòng
  vì mã phòng (ND.101, B.103...) ổn định hơn tên tòa nhà.
- ``canonical_location()``: chuẩn hóa tên người dùng gõ về đúng tên trong CSDL khi khớp; không khớp
  thì giữ nguyên chữ người dùng nhập.
"""
from __future__ import annotations

import re
import unicodedata

from src.database_query.buildings_manager import get_buildings, get_rooms

INACTIVE_SUFFIX = " (ngừng hoạt động)"
_BUILDING_PREFIX = re.compile(r"^(giảng đường|tòa nhà|toà nhà|nhà)\s+")


def normalize(text) -> str:
    """Chữ thường, gộp khoảng trắng, chuẩn hóa Unicode: so sánh không phân biệt hoa/thường."""
    text = unicodedata.normalize("NFC", "" if text is None else str(text))
    return re.sub(r"\s+", " ", text).strip().casefold()


def _building_key(text) -> str:
    """Bỏ tiền tố chung để "Giảng đường Nguyễn Đăng" và "Nguyễn Đăng" là một."""
    return _BUILDING_PREFIX.sub("", normalize(text))


def load_place_catalog() -> list[dict]:
    """[{label, building, room, inactive}] theo thứ tự đang hoạt động trước, rồi tên A-Z."""
    items: list[dict] = []
    for building in get_buildings(include_deleted=True):
        building_inactive = bool(int(building.get("is_deleted") or 0))
        for room in get_rooms(int(building["id"]), include_deleted=True):
            inactive = building_inactive or bool(int(room.get("is_deleted") or 0))
            label = f'{building["ten_toa"]} / {room["ten_phong"]}'
            items.append({
                "label": label + (INACTIVE_SUFFIX if inactive else ""),
                "building": building["ten_toa"],
                "room": room["ten_phong"],
                "inactive": inactive,
            })
    items.sort(key=lambda item: item["inactive"])  # sắp ổn định: giữ thứ tự tòa nhà/phòng
    return items


def match_place(building, room, catalog: list[dict]) -> dict | None:
    """Mục danh mục ứng với báo cáo, hoặc None nếu phòng không có trong CSDL."""
    room_key = normalize(room)
    if not room_key:
        return None
    candidates = [item for item in catalog if normalize(item["room"]) == room_key]
    if len(candidates) <= 1:
        return candidates[0] if candidates else None
    # Cùng mã phòng ở nhiều tòa nhà: cần tên tòa nhà để phân biệt.
    same_building = [i for i in candidates if _building_key(i["building"]) == _building_key(building)]
    return same_building[0] if len(same_building) == 1 else None


def canonical_location(building, room, catalog: list[dict] | None = None) -> tuple[str, str]:
    """Tên tòa nhà/phòng đúng như trong CSDL nếu người dùng gõ khớp (kể cả khác hoa/thường,
    thừa khoảng trắng, thêm/bớt "Giảng đường"); ngược lại giữ nguyên chữ đã nhập."""
    building_text, room_text = str(building or "").strip(), str(room or "").strip()
    catalog = load_place_catalog() if catalog is None else catalog
    for item in catalog:
        if (normalize(item["room"]) == normalize(room_text)
                and _building_key(item["building"]) == _building_key(building_text)):
            return item["building"], item["room"]
    return building_text, room_text


def example_location(catalog: list[dict] | None = None) -> tuple[str, str]:
    """Một cặp (tòa nhà, phòng) đang hoạt động trong CSDL để gợi ý trong ô nhập."""
    catalog = load_place_catalog() if catalog is None else catalog
    for item in catalog:
        if not item["inactive"]:
            return item["building"], item["room"]
    return "Tên tòa nhà", "Mã phòng"
