"""
Names of the columns the data layer adds to every section frame, and the combo box sentinel for "no selection".

`RESERVED_COLUMN_NAMES` are refused as signal or info column because they would collide with those added columns.
"""

COMBO_BOX_NO_SELECTION = "<No selection>"
INDEX_COL = "index"
SECTION_INDEX_COL = "section_index"
IS_PEAK_COL = "is_peak"
IS_MANUAL_COL = "is_manual"
IS_MARKER_COL = "is_marker"
TIMESTAMP_COL = "timestamp"  # the file's clock time per row, when the file has a date-time column
DATE_COL = "date"  # result columns split from TIMESTAMP_COL for the export
TIME_COL = "time"
CONTAINS_MARKER_COL = "contains_marker"  # result column: the peak / window / section touches a marked sample
# Double beat check (`sv_data.double_beats`). Per sample, present only after a check: the marks of its window.
IS_HEIGHT_STEP_COL = "is_height_step"
SPACING_PATTERN_COL = "spacing_pattern"  # 0, or the period (2 or 3) of the window's spacing pattern; also a result column
IS_SPACING_IRREGULAR_COL = "is_spacing_irregular"
IS_RATE_ELEVATED_COL = "is_rate_elevated"
DOUBLE_BEAT_COLS = (IS_HEIGHT_STEP_COL, SPACING_PATTERN_COL, IS_SPACING_IRREGULAR_COL, IS_RATE_ELEVATED_COL)
# Result columns: the peak / rate window lies in a stretch with that mark.
HEIGHT_STEP_COL = "height_step"
SPACING_IRREGULAR_COL = "spacing_irregular"
RATE_ELEVATED_COL = "rate_elevated"
DOUBLE_BEAT_RESULT_COLS = (HEIGHT_STEP_COL, SPACING_PATTERN_COL, SPACING_IRREGULAR_COL, RATE_ELEVATED_COL)
RISE_HEIGHT_COL = "rise_height"  # result column: height gained from the trough before a peak (valleys: depth)
RISE_TIME_COL = "rise_time"  # result column: seconds from that trough to the peak
RESERVED_COLUMN_NAMES = frozenset(
    [COMBO_BOX_NO_SELECTION, INDEX_COL, SECTION_INDEX_COL, IS_PEAK_COL, IS_MANUAL_COL, IS_MARKER_COL, TIMESTAMP_COL,
     *DOUBLE_BEAT_COLS]
)
