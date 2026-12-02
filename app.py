import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from caption_text import normalize_text
import streamlit as st

st.set_page_config(
    page_title="CCN-Check",
    layout='wide',
)

st.title("CCN-Check")
st.write("Check caption timing against detected sound intervals.")

st.info(
    "Prototype: detects sound, not spoken words."
    "Results support human review."
)

uploaded_video = st.file_uploader(
    "Upload a video",
    type=["mp4","mov","mkv"],
)
expected_caption = st.text_input(
    "Expected on-screen caption",
    value='May cause dizziness',
)
if uploaded_video is not None:
    st.video(uploaded_video)
current_inputs = (
    uploaded_video.file_id if uploaded_video is not None else None,
    expected_caption,
)
if st.session_state.get("result_inputs") != current_inputs:
    st.session_state.pop("report",None)
    st.session_state.pop("checker_output",None)
if st.button("Analyze video"):
    st.session_state.pop("report",None)
    st.session_state.pop("checker_output",None)

    if uploaded_video is None:
        st.error("Please upload a video.")
    elif uploaded_video.size > 25 * 1024 * 1024:
        st.error("For this demo, please use a video under 25 MB.")
    elif not normalize_text(expected_caption):
        st.error("Please enter the expected caption.")
    else:
        project_dir = Path(__file__).resolve().parent

        try:
            with st.spinner("Scanning video and checking coverage..."):
                with TemporaryDirectory(prefix="ccn-web-") as temp_dir:
                    temp_path = Path(temp_dir)
                    suffix = Path(uploaded_video.name).suffix.lower()
                    video_path = temp_path/f"input{suffix}"
                    report_path = temp_path/"case.json"

                    video_path.write_bytes(uploaded_video.getvalue())

                    subprocess.run(
                        [
                            sys.executable,
                            str(project_dir / "scan_caption.py"),
                            str(video_path),
                            expected_caption,
                            str(report_path),
                        ],
                        cwd=temp_path,
                        capture_output=True,
                        text=True,
                        check=True,
                        timeout=300,
                    )

                    checked = subprocess.run(
                        [
                            sys.executable,
                            str(project_dir / "ccn_check.py"),
                            str(report_path),
                        ],
                        cwd=temp_path,
                        capture_output=True,
                        text=True,
                        check=True,
                        timeout=30,
                    )
                    st.session_state["report"] = report_path.read_text(
                        encoding="utf-8"
                    )
                    st.session_state['checker_output'] = checked.stdout
                    st.session_state['result_inputs'] = current_inputs

        except subprocess.TimeoutExpired:
            st.error("Analysis timed out. please try a shorter video.") 
        except subprocess.CalledProcessError as error:
            detail = error.stderr.strip() or error.stdout.strip()
            st.error(detail or "Analysis failed.")
        except OSError as error:
            st.error(f"Could not process the video:{error}")

if 'report' in st.session_state:
    st.subheader("Analysis results")
    st.code(st.session_state['checker_output'], language="text")

    st.download_button(
        "Download timing evidence",
        data=st.session_state['report'],
        file_name="ccn_check_case.json",
        mime="application/json",
    )    

