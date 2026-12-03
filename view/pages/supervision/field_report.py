import pandas as pd
import streamlit as st
from src.database_query import notifications as db
from view.component.report_list import render_request_list
from src.services.load_report_record import _load_records
from src.services.report_locations import canonical_location, example_location, load_place_catalog

st.set_page_config(layout="wide", page_title="Biên bản ca thi", page_icon=":material/description:")

st.markdown("""
<style>
.block-container {padding-top:1.5rem; padding-bottom:1rem; max-width:100%;}
.page-heading h1 {font-size:1.65rem; margin:0; color:var(--text-color);}
.page-subtitle {color:var(--secondary-text-color); margin:.25rem 0 1.2rem 0; font-size:.92rem;}
div[data-testid="stDataFrame"] {width:100%;}
</style>
""", unsafe_allow_html=True)


st.markdown('<div class="page-heading"><h1>Biên bản ca thi</h1></div>', unsafe_allow_html=True)
st.markdown('<p class="page-subtitle">Tra cứu biên bản, lọc theo trạng thái và gửi biên bản cho quản trị viên.</p>', unsafe_allow_html=True)

left, export_col, right = st.columns([5, 1.5, 1.5], vertical_alignment="center")

@st.dialog("Gửi biên bản ca thi", width="large")
def field_dialog():
    catalog = load_place_catalog()
    example_building, example_room = example_location(catalog)  # gợi ý lấy từ CSDL
    with st.form("field_report_form", clear_on_submit=False):
        c1, c2, c3 = st.columns(3)
        with c1:
            mon_thi = st.text_input("Môn thi", placeholder="Ví dụ: Tin học đại cương")
        with c2:
            toa_nha = st.text_input("Tòa nhà", placeholder=f"Ví dụ: {example_building}")
        with c3:
            phong_thi = st.text_input("Phòng thi", placeholder=f"Ví dụ: {example_room}")
        ghi_chu = st.text_area(
            "Ghi chú giáo viên",
            placeholder="Danh sách vi phạm do giáo viên ghi nhận và xác nhận trong ca thi.",
            height=130,
        )
        submitted = st.form_submit_button("Gửi biên bản cho quản trị viên", type="primary", use_container_width=True)
    if submitted:
        if not mon_thi.strip() or not toa_nha.strip() or not phong_thi.strip():
            st.warning("Vui lòng nhập môn thi, tòa nhà và phòng thi.")
        elif "professor_id" not in st.session_state:
            st.error("Không tìm thấy thông tin tài khoản đang đăng nhập.")
        else:
            try:
                # Gõ khớp tòa nhà/phòng trong CSDL thì lưu đúng tên chuẩn để bộ lọc tìm được.
                toa_nha, phong_thi = canonical_location(toa_nha, phong_thi, catalog)
                db.create_request(
                    st.session_state["professor_id"],
                    db.REQUEST_FIELD_REPORT,
                    {"mon_thi": mon_thi.strip(), "toa_nha": toa_nha.strip(), "phong_thi": phong_thi.strip(), "ghi_chu": ghi_chu.strip()},
                )
                st.success("Đã gửi biên bản. Quản trị viên sẽ nhận được thông báo.")
                st.rerun()
            except Exception as exc:
                st.error(f"Không gửi được biên bản: {exc}")

with left:
    st.markdown("### Danh sách biên bản")
with right:
    if st.button("＋ Tạo biên bản", type="primary", use_container_width=True, key="open_field_dialog"):
        field_dialog()


frame = _load_records("field")
render_request_list(
    frame,
    kind="field",
    key_prefix="field_report",
    height=520,
    export_slot=export_col.empty(),
)
