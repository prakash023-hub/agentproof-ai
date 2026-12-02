def summarize_coverage(report):
    checks = {
        item["check"]
        for item in report.get("findings", [])
    }

    return {
        "caption_wording": (
            "comparison_available"
            if "caption_wording" in checks
            else "not_assessed"
        ),
        "speech_caption_timing": (
            "unreviewed_estimate_available"
            if report.get("comparison") is not None
            else "not_established"
        ),
        "caption_layout": (
            "single_frame_measurements_available"
            if "layout_evidence" in report
            else "not_assessed"
        ),
        "caption_contrast": (
            "single_frame_heuristic_available"
            if "contrast_evidence" in report
            else "not_assessed"
        ),
        "speech_timing_accuracy": "not_validated",
        "consumer_language_understandability": "not_assessed",
        "audio_volume_articulation_and_pacing": "not_assessed",
        "visual_and_audio_distractions": "not_assessed",
        "overall_readability": "not_assessed",
        "overall_regulatory_compliance": "not_determined",
    }