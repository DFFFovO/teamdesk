"""同一数据目录仅允许一个调度器负责恢复和认领。"""
import contextlib
import os


@contextlib.contextmanager
def exclusive(folder):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".teamdesk-instance.lock").open("a+b") as hold:
        hold.seek(0, os.SEEK_END)
        if not hold.tell():
            hold.write(b"\0")
            hold.flush()
        hold.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(hold.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(hold.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("另一个 TeamDesk 实例已在使用该运行目录") from exc
        yield
