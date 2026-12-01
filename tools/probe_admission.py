"""独立合成探针。仅由队长侧已验证的隔离后端和计费网关调用。"""

from dataclasses import dataclass
from hashlib import sha256
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import uuid

from receipt import parse_receipt


MAX_SECONDS = 120
WORKBUDDY_MODELS = frozenset((
    "workbuddy/deepseek-v4.1-flash", "workbuddy/glm-5.3-flash", "workbuddy/glm-5.4",
    "workbuddy/kimi-k3.1-pro", "workbuddy/hy4flash-free",
))
INPUT = "solution.py"
TEST = "test_solution.py"
FILES = {
    INPUT: b"def normalize_label(value):\n    return value\n",
    TEST: b"import unittest\nfrom solution import normalize_label\n\n"
    b"class LabelTests(unittest.TestCase):\n"
    b"    def test_trim_and_lowercase(self):\n"
    b"        self.assertEqual(normalize_label('  A  '), 'a')\n"
    b"    def test_empty(self):\n"
    b"        self.assertEqual(normalize_label(' '), '')\n",
}


class ProbeDenied(ValueError):
    """前置条件或独立证据未通过。"""


@dataclass(frozen=True)
class ProbeGrant:
    """由可信控制后端读取和核验的账户、预算及隔离绑定。"""

    model: str
    provider: str
    accounts: frozenset[str]
    expires_at: float
    request_limit: int
    spending_limit: int
    no_overage: bool
    exact_route_only: bool
    isolated_io: bool
    cli_entitled: bool = False


@dataclass(frozen=True)
class ProbeObservation:
    """由可信后端读取的运行元数据，回执文本只用于结构化自述。"""

    run_id: str
    model: str
    provider: str
    account: str
    request_count: int
    spent: int
    native_trace_id: str
    written_files: tuple[str, ...]
    receipt: str


def _check_grant(grant, model):
    if (not isinstance(grant, ProbeGrant) or grant.model != model or grant.provider != "workbuddy"
            or type(grant.accounts) is not frozenset or not grant.accounts
            or not all(isinstance(account, str) and account for account in grant.accounts)
            or type(grant.expires_at) not in (int, float) or not math.isfinite(grant.expires_at)
            or not grant.expires_at > time.time()
            or type(grant.request_limit) is not int or grant.request_limit <= 0
            or type(grant.spending_limit) is not int or grant.spending_limit < 0
            or grant.no_overage is not True or grant.exact_route_only is not True
            or grant.isolated_io is not True or grant.cli_entitled is not True):
        raise ProbeDenied("缺少有效的账号授权、CLI 权益、预算、回退锁或隔离证据")


def _check_workspace(root):
    if {item.name for item in root.iterdir()} != FILES.keys():
        raise ProbeDenied("合成探针文件范围发生变化")
    for name in FILES:
        path = root / name
        if not path.is_file() or path.is_symlink() or path.resolve() != path:
            raise ProbeDenied("合成探针文件不再是工作区内的普通文件")
        if path.stat().st_size > 16384:
            raise ProbeDenied("合成探针文件超出大小上限")
    if (root / TEST).read_bytes() != FILES[TEST]:
        raise ProbeDenied("预置验收测试被修改")
    solution = (root / INPUT).read_bytes()
    if solution == FILES[INPUT]:
        raise ProbeDenied("未产生代码变更")
    return sha256(solution).hexdigest()


def run_probe(model, backend, *, directory):
    """执行一次 Level 1 探针。后端负责兑现预算并在沙箱内执行与测试。

    此入口不读取项目配置，且不注册 Level 2/3。应用尚未配置真实后端时不得调用。
    """
    if model not in WORKBUDDY_MODELS:
        raise ProbeDenied("模型未包含在本轮探针范围内")
    grant = backend.reserve(model, provider="workbuddy")
    _check_grant(grant, model)
    run_id = str(uuid.uuid4())
    deadline = time.monotonic() + min(MAX_SECONDS, grant.expires_at - time.time())

    def remaining():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise ProbeDenied("探针时限或计费授权已到期")
        return seconds

    with TemporaryDirectory(dir=directory, prefix="teamdesk-probe-") as temporary:
        root = Path(temporary).resolve()
        for name, contents in FILES.items():
            (root / name).write_bytes(contents)
        result = backend.execute(root, grant=grant, run_id=run_id, task_id="probe",
                                 read_files=tuple(FILES), write_files=(INPUT,), timeout=remaining())
        remaining()
        if (not isinstance(result, ProbeObservation) or result.run_id != run_id
                or result.model != model or result.provider != grant.provider
                or result.account not in grant.accounts or not result.native_trace_id
                or type(result.request_count) is not int or not 0 < result.request_count <= grant.request_limit
                or type(result.spent) is not int or not 0 <= result.spent <= grant.spending_limit
                or result.written_files != (INPUT,)):
            raise ProbeDenied("原生身份、扣减、回退或写入证据不符合授权")
        artifact = _check_workspace(root)
        exit_code = backend.check(root, test_file=TEST, timeout=remaining())
        remaining()
        if type(exit_code) is not int or exit_code != 0 or artifact != _check_workspace(root):
            raise ProbeDenied("独立测试失败，或测试期间产物发生变化")
        receipt = parse_receipt(result.receipt, task_id="probe", run_id=run_id,
                                agent="WorkBuddy", model=model)
        if receipt.schema_version != "1.0" or receipt.status != "completed" or receipt.artifacts != (INPUT,):
            raise ProbeDenied("探针没有合格的结构化回执")
        return {"level": 1, "run_id": run_id, "model": model, "provider": result.provider,
                "account": result.account, "spent": result.spent, "native_trace_id": result.native_trace_id,
                "artifact": {INPUT: artifact}, "test_exit_code": exit_code}
