from datetime import datetime

TITLE = '河道疏浚泥驳排靠'
MODEL_LABEL = '泊松广义线性回归'
TARGET_NAME = '预计占泊半小时数'
CLASSIFIER = False
TARGET_MAX = 46
HIGH_FIRST = True
QUANTILE = None
EXPOSURE_LIMIT = 27.6
SIGNALS = (('silt_m3', '申报泥量/m³', 30.0, 380.0), ('tide_gap', '距适航潮窗/小时', 0.0, 7.0), ('unload_rate', '卸载速率/m³-h', 24.0, 130.0))
COHORTS = ('双舱驳', '浅吃水驳', '自航运泥船')
CROSS_FIELDS = (0, 2)
MIN_GROUP = 6
CHANNELS = ('靠泊窗', '带缆工位', '调度通行位')
CHANNEL_LIMITS = (10, 9, 8)
CAPACITY_LABEL = '靠泊窗'
AREA_LIMIT = 2
MAX_AREA_SHARES = {}
DEFAULT_BUDGET = 17
HISTORIC_SNAPSHOT_HOURS = 1.5
EMBARGO_HOURS = 48
VALIDATION_START = datetime.fromisoformat('2026-09-16T00:00:00+00:00')
EVALUATION_END = datetime.fromisoformat('2026-10-10T00:00:00+00:00')
FREEZE = datetime.fromisoformat('2026-10-15T12:00:00+00:00')
