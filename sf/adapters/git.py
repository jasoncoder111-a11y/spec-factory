"""git CLI 어댑터: VersionControl(T-07)·Workspace(T-14)·ChangeHistory(T-22)·KitSource(T-26) 구현."""

from __future__ import annotations

import tarfile
from collections.abc import Callable
from pathlib import Path

from sf.adapters.process import FolderRunner, Runner, run_command, run_in
from sf.approval.ports import HistoryUnavailable
from sf.gate.protection import is_test_file
from sf.production.ports import TrackerUnavailable


class GitCli:
    """로컬 git 저장소를 만들고 전체를 커밋한다. 실패하면 CalledProcessError."""

    def __init__(self, runner: Runner = run_command) -> None:
        self._run = runner

    def _git(self, target: Path, *args: str) -> None:
        self._run(["git", "-C", str(target), *args]).check_returncode()

    def init(self, target: Path) -> None:
        self._git(target, "init", "-q")

    def commit_all(self, target: Path, message: str) -> None:
        self._git(target, "add", "-A")
        self._git(target, "commit", "-q", "-m", message)


class GitWorkspace:
    """sf run 이 쓰는 대상 프로젝트의 git 작업 폴더 (T-14). 실패하면 CalledProcessError."""

    def __init__(self, root: Path, runner: FolderRunner = run_in) -> None:
        self._root = root
        self._run = runner

    def _git(self, *args: str) -> str:
        result = self._run(["git", *args], self._root, None)
        result.check_returncode()
        return result.stdout.strip()

    def start_branch(self, name: str) -> None:
        """있으면 그 브랜치로, 없으면 지금 커밋에서 새로 만든다. 이미 쌓인 커밋을 버리지 않는다."""
        exists = self._run(
            ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{name}"], self._root, None
        )
        self._git("checkout", "-q", name) if exists.returncode == 0 else self._git(
            "checkout", "-q", "-b", name
        )

    def _pending(self) -> list[str]:
        """아직 커밋하지 않은 파일. 실행 기록 폴더 .sf/ 는 뺀다."""
        changed = self._git("diff", "--name-only", "--no-renames", "--relative", "-z", "HEAD")
        added = self._git("ls-files", "--others", "--exclude-standard", "-z")
        return sorted({p for p in (changed + "\0" + added).split("\0")
                       if p and not p.startswith(".sf/")})  # fmt: skip

    def uncommitted(self) -> tuple[str, ...]:
        """아직 커밋하지 않은 파일. .sf/ 는 뺀다 (sf approve final, T-24)."""
        return tuple(self._pending())

    def uncommitted_elsewhere(self, branch: str) -> tuple[str, ...]:
        """지금 다른 브랜치에 있으면 커밋하지 않은 파일. branch 위의 것은 이어서 할 일이다."""
        current = self._run(["git", "symbolic-ref", "--short", "-q", "HEAD"], self._root, None)
        return () if current.stdout.strip() == branch else tuple(self._pending())

    def _set_aside(self, label: str, chosen: Callable[[str], bool]) -> tuple[str, ...]:
        """고른 파일을 git stash 에 넣는다. 지우지 않아 되살릴 수 있다 (T-22).

        에이전트가 git rm·mv·add -N 을 했으면 stash 가 실패하거나 지운 파일이 빠지므로
        인덱스를 먼저 비운다. 작업 폴더의 내용은 바뀌지 않는다.
        """
        self._git("reset", "-q")
        paths = tuple(p for p in self._pending() if chosen(p))
        if paths:
            self._git("stash", "push", "-q", "--include-untracked", "-m", label, "--", *paths)
        return paths

    def set_aside_code(self, label: str) -> tuple[str, ...]:
        return self._set_aside(
            label, lambda p: "tests" not in Path(p).parts and not is_test_file(p)
        )

    def set_aside_all(self, label: str) -> tuple[str, ...]:
        return self._set_aside(label, lambda p: True)

    def pending_tests(self) -> dict[str, str]:
        """아직 커밋하지 않은(고쳤거나 새로 만든) 테스트 파일의 경로와 본문 (T-22)."""
        files = {path: self._root / path for path in self._pending() if is_test_file(path)}
        return {p: f.read_text(encoding="utf-8", errors="replace")
                for p, f in files.items() if f.is_file()}  # fmt: skip

    def commit_all(self, message: str) -> str | None:
        """실행 기록 폴더 .sf/ 와 빌드 묶음 build-kit/ 은 커밋하지 않는다(공장 기록은 공장 DB 와
        .sf/runs 에, 빌드 묶음은 USB 로 옮길 산출물이다, T-26)."""
        self._git("add", "-A", "--", ".", ":(exclude).sf", ":(exclude)build-kit")
        staged = self._run(["git", "diff", "--cached", "--quiet"], self._root, None)
        if staged.returncode == 0:
            return None
        self._git("commit", "-q", "-m", message)
        return self.head()

    def head(self) -> str:
        return self._git("rev-parse", "HEAD")

    def export(self, dest: Path, ref: str = "HEAD") -> None:
        """ref 의 추적 파일을 dest 에 푼다 (build-kit src/, T-26). 실패하면 CalledProcessError."""
        dest.mkdir(parents=True, exist_ok=True)
        archive = dest.with_name(dest.name + ".tar")
        try:
            self._git("archive", "--format=tar", "-o", str(archive), ref)
            with tarfile.open(archive) as tar:
                tar.extractall(dest, filter="data")
        finally:
            archive.unlink(missing_ok=True)

    def checkout(self, dest: Path, commit: str) -> None:
        """commit 을 꺼낸 새 작업 폴더 (재현 실행, T-32). 객체를 빌려 쓰는 복제라 원래 저장소에는
        작업 폴더 목록도 브랜치도 남지 않는다. 실패하면 CalledProcessError."""
        self._git("clone", "-q", "--shared", "--no-checkout", str(self._root), str(dest))
        self._git("-C", str(dest), "checkout", "-q", "--detach", commit)

    def has_commit(self, commit: str) -> bool:
        return self._commit_of(commit) is not None

    def commits(self, since: str | None, until: str) -> tuple[tuple[str, str, str], ...]:
        """since 다음부터 until 까지의 커밋(병합 제외) (해시, 날짜, 제목), 오래된 순 (T-29)."""
        span = until if since is None else f"{since}..{until}"
        out = self._git("log", "--no-merges", "--reverse", "--format=%H%x09%cI%x09%s", span)
        rows = (line.split("\t", 2) for line in out.splitlines() if line)
        return tuple((sha, date, subject) for sha, date, subject in rows)

    def changed_files(self, before: str, after: str) -> tuple[tuple[str, str], ...]:
        """두 커밋 사이에 바뀐 파일 (상태 A·M·D, 경로) (T-29)."""
        out = self._git("diff", "--no-renames", "--name-status", "-z", before, after)
        parts = [p for p in out.split("\0") if p]
        return tuple(zip(parts[::2], parts[1::2], strict=True))

    def find_commit(self, message: str) -> str | None:
        found = self._run(
            ["git", "log", "-1", "--format=%H", "--fixed-strings", f"--grep={message}"],
            self._root,
            None,
        )
        sha = found.stdout.strip()
        return sha if found.returncode == 0 and sha else None

    def push(self, branch: str) -> None:
        result = self._run(["git", "push", "-q", "-u", "origin", branch], self._root, None)
        if result.returncode != 0:
            raise TrackerUnavailable(result.stderr.strip() or f"git push 실패: {branch}")

    def has_remote(self) -> bool:
        return self._run(["git", "remote", "get-url", "origin"], self._root, None).returncode == 0

    def merged(self, branch: str) -> bool:
        """branch 끝 커밋이 main 에 들어갔는가. 원격이 있으면 받아 와서 origin/main 과 견준다."""
        target, ref = "main", branch
        if self.has_remote():
            self._run(["git", "fetch", "-q", "origin"], self._root, None)
            target, ref = "origin/main", f"origin/{branch}"
        found = self._run(["git", "rev-parse", "-q", "--verify", ref], self._root, None)
        if found.returncode != 0:
            return False
        check = ["git", "merge-base", "--is-ancestor", ref, target]
        return self._run(check, self._root, None).returncode == 0

    def _commit_of(self, ref: str) -> str | None:
        args = ["git", "rev-parse", "-q", "--verify", f"{ref}^{{commit}}"]
        found = self._run(args, self._root, None)
        return found.stdout.strip() if found.returncode == 0 else None

    def _main_tip(self) -> str | None:
        """기본 브랜치의 끝. 원격이 있으면 받아 와서 origin/main, 아직 없으면 로컬 main."""
        if self.has_remote():
            self._run(["git", "fetch", "-q", "origin"], self._root, None)
            if tip := self._commit_of("refs/remotes/origin/main"):
                return tip
        return self._commit_of("refs/heads/main")

    def changed_since(self, commit: str) -> tuple[str, ...]:
        """승인한 commit 과 main 끝의 차이. main 이 아직 commit 앞이면 바뀐 것이 없다 (T-22).

        --no-renames 로 이름 바꾸기를 지움과 새 파일로 받아 옛 이름과 새 이름이 모두 나온다.
        """
        approved, tip = self._commit_of(commit), self._main_tip()
        if approved is None:
            raise HistoryUnavailable(f"승인한 커밋 {commit[:12]} 을 git 에서 찾을 수 없습니다")
        if tip is None:
            raise HistoryUnavailable("기본 브랜치 main 을 git 에서 찾을 수 없습니다")
        ahead = ["git", "merge-base", "--is-ancestor", tip, approved]
        if self._run(ahead, self._root, None).returncode == 0:
            return ()
        args = ["git", "diff-tree", "-r", "--no-renames", "--name-only", "--relative", "-z"]
        diff = self._run([*args, approved, tip], self._root, None)
        if diff.returncode != 0:
            raise HistoryUnavailable(f"승인한 커밋 {commit[:12]} 과 main 을 비교하지 못했습니다")
        return tuple(p for p in diff.stdout.split("\0") if p)


def backend_target(root: Path, runner: FolderRunner = run_in) -> tuple[str, str] | None:
    """backend 승인 대상: (HEAD 커밋, backend 트리 해시). git 저장소가 아니면 None (T-12).

    트리 해시는 backend/ 가 바뀔 때만 바뀌어, 화면 작업 커밋이 backend 승인을 무효로 하지 않는다.
    """
    commit = runner(["git", "rev-parse", "HEAD"], root, None)
    tree = runner(["git", "rev-parse", "HEAD:backend"], root, None)
    if commit.returncode != 0:
        return None
    tree_hash = tree.stdout.strip() if tree.returncode == 0 else commit.stdout.strip()
    return commit.stdout.strip(), tree_hash
