"""pytest 启动配置：将项目根目录加入 sys.path，确保所有包导入稳定。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
