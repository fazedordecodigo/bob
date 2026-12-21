from __future__ import annotations

import argparse
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from bob_quality.check import KNOWN_GATES, run_check, unknown_gates
from bob_quality.config import Config, ConfigError, reject_config_types, resolve_language
from bob_quality.diff import is_option_like
from bob_quality.doctor import run_doctor
from bob_quality.exit_codes import CONFIG_OR_TOOL, PASSED
from bob_quality.messages import DEFAULT_LANGUAGE, Language, reason, render, t
from bob_quality.mutate import since_last_run, untested_targets, waivable_targets
from bob_quality.report import write_saved_markdown
from bob_quality.secrets_gate import secret_waiver_id
from bob_quality.setup_cmd import run_setup
from bob_quality.update import run_update, version_lines
from bob_quality.waivers import WaiverError, add_waiver, gate_waiver_id, reject_waiver_syntax


class _Parser(argparse.ArgumentParser):
    class Help(Exception):
        pass

    class Usage(Exception):
        pass

    def exit(self, status: int = 0, message: str | None = None) -> NoReturn:
        if message is not None:
            sys.stderr.write(message)
        if status == 0:
            raise self.Help
        raise self.Usage


class _Version(argparse.Action):
    def __init__(
        self,
        option_strings: list[str],
        dest: str,
        lang: Language,
        help: str,
    ) -> None:
        super().__init__(
            option_strings,
            dest,
            nargs=0,
            default=argparse.SUPPRESS,
            help=help,
        )
        self.lang = lang

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: object,
        option_string: str | None = None,
    ) -> None:
        print("\n".join(version_lines(Path.cwd(), self.lang)))
        parser.exit()


@dataclass(frozen=True)
class _HelpShown:
    pass


@dataclass(frozen=True)
class _Rejected:
    pass


@dataclass(frozen=True)
class _Ready:
    lang: Language
    args: argparse.Namespace


_Invocation = _HelpShown | _Rejected | _Ready

_MISPLACED_CONFIG = "misplaced_config"


def build_parser(lang: Language = DEFAULT_LANGUAGE) -> _Parser:
    parser = _Parser(
        prog="bob",
        description=t(lang, "cli.description"),
    )
    _add_lang(parser, lang)
    parser.add_argument(
        "--version",
        action=_Version,
        lang=lang,
        help=t(lang, "cli.version"),
    )
    parser.add_argument(
        "--config",
        dest=_MISPLACED_CONFIG,
        default=argparse.SUPPRESS,
        help=argparse.SUPPRESS,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help=t(lang, "cli.check"))
    _add_shared(check, lang)
    check.add_argument("--gates", type=_parse_gates, help=t(lang, "cli.gates"))
    check.add_argument(
        "--format",
        default="both",
        choices=("md", "json", "both"),
    )
    _add_dry_limits(check)

    crap = sub.add_parser("crap", help=t(lang, "cli.crap"))
    _add_shared(crap, lang)
    crap.add_argument("--threshold", type=_max_crap)
    crap.add_argument("--coverage-file")

    dry = sub.add_parser("dry", help=t(lang, "cli.dry"))
    _add_shared(dry, lang)
    _add_dry_limits(dry)

    deps = sub.add_parser("deps", help=t(lang, "cli.deps"))
    _add_shared(deps, lang)

    mutate = sub.add_parser("mutate", help=t(lang, "cli.mutate"))
    _add_shared(mutate, lang)
    mutate.add_argument(
        "--since-last-run",
        action="store_true",
        help=t(lang, "cli.since_last_run"),
    )
    mutate.add_argument("--max-workers", type=_max_workers)

    report = sub.add_parser(
        "report",
        help=t(lang, "cli.report"),
        description=t(lang, "cli.report"),
    )
    report.add_argument("--in", dest="in_dir", default=".bob/", metavar="DIR")
    report.add_argument("--out", dest="out_file", default=".bob/report.md", metavar="FILE")
    _add_lang(report, lang)

    waive = sub.add_parser("waive", help=t(lang, "cli.waive"))
    waive.add_argument("target", help=t(lang, "cli.waive_target"))
    waive.add_argument("--reason")
    _add_lang(waive, lang)

    doctor = sub.add_parser("doctor", help=t(lang, "cli.doctor"))
    doctor.add_argument(
        "--install",
        action="store_true",
        help=t(lang, "cli.install"),
    )
    _add_lang(doctor, lang)

    setup = sub.add_parser("setup", help=t(lang, "cli.setup"))
    _add_lang(setup, lang)
    update = sub.add_parser("update", help=t(lang, "cli.update"))
    _add_lang(update, lang)

    return parser


# O mutmut abre um Pool com esse número de processos, e cada um segura dois
# descritores no processo pai. Com 256 arquivos abertos, o padrão do macOS, 128 já falham.
_WORKER_CEILING = 64


def _max_crap(text: str) -> float:
    try:
        return Config(max_crap=float(text)).max_crap
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"invalid value: {text!r} (use a finite number greater than 0)"
        ) from None


def _parse_gates(text: str) -> str:
    tokens = [part.strip() for part in text.split(",")]
    bad = unknown_gates(tokens)
    if bad:
        shown = ", ".join('""' if gate == "" else gate for gate in bad)
        available = ", ".join(KNOWN_GATES)
        raise argparse.ArgumentTypeError(f"unknown gate: {shown} (available: {available})")
    return ",".join(tokens)


def _max_workers(text: str) -> int:
    try:
        count = int(text)
        if 1 <= count <= _WORKER_CEILING:
            return count
    except ValueError:
        pass
    raise argparse.ArgumentTypeError(
        f"invalid value: {text!r} (use an integer from 1 to {_WORKER_CEILING})"
    )


def _add_shared(parser: argparse.ArgumentParser, lang: Language) -> None:
    parser.add_argument("--base", default=None)
    parser.add_argument("--config", default=None)
    parser.add_argument("--out", default=".bob/")
    _add_lang(parser, lang)


def _add_lang(parser: argparse.ArgumentParser, lang: Language) -> None:
    parser.add_argument("--lang", default=None, help=t(lang, "cli.lang"))


def _add_dry_limits(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--dry-fail", action="store_true")
    parser.add_argument("--max-new-clones", type=int)


def _parse(argv: list[str] | None) -> _Invocation:
    try:
        lang = _language(argv)
        parser = build_parser(lang)
        args = parser.parse_args(argv)
        if hasattr(args, _MISPLACED_CONFIG):
            value = getattr(args, _MISPLACED_CONFIG)
            if hasattr(args, "config"):
                parser.error(
                    "--config goes after the command: "
                    + shlex.join(["bob", args.command, "--config", value])
                )
            parser.error(f"{args.command} does not accept --config")
    except ConfigError as exc:
        print(render(reason(exc), DEFAULT_LANGUAGE), file=sys.stderr)
        return _Rejected()
    except _Parser.Usage:
        return _Rejected()
    except _Parser.Help:
        return _HelpShown()
    if _negative_ceiling(args):
        print(t(DEFAULT_LANGUAGE, "cli.max_new_clones_negative"), file=sys.stderr)
        return _Rejected()
    if _option_like_base(args):
        print(t(DEFAULT_LANGUAGE, "cli.base_option", base=args.base), file=sys.stderr)
        return _Rejected()
    return _Ready(lang, args)


def _option_like_base(args: argparse.Namespace) -> bool:
    base = getattr(args, "base", None)
    return base is not None and is_option_like(base)


def _negative_ceiling(args: argparse.Namespace) -> bool:
    ceiling = getattr(args, "max_new_clones", None)
    return ceiling is not None and ceiling < 0


def _stop_code(seen: _HelpShown | _Rejected) -> int:
    if isinstance(seen, _HelpShown):
        return PASSED
    if isinstance(seen, _Rejected):
        return CONFIG_OR_TOOL
    raise AssertionError(type(seen).__name__)


def main(argv: list[str] | None = None) -> int:
    seen = _parse(argv)
    if not isinstance(seen, _Ready):
        return _stop_code(seen)
    lang = seen.lang
    args = seen.args
    cwd = Path.cwd()
    blocked = _blocked_config(cwd, getattr(args, "config", None))
    if blocked is not None:
        return blocked
    if args.command == "doctor":
        return run_doctor(install=args.install, lang=lang)
    if args.command == "setup":
        return run_setup(Path.cwd(), lang)
    if args.command == "update":
        return run_update(Path.cwd(), lang)
    if args.command == "waive":
        return _waive_command(cwd, args, lang)
    if args.command == "report":
        return _report_command(cwd, args, lang)
    return _dispatch(
        args, cwd, _resolve_out(cwd, args.out), _resolve_config(cwd, args.config), lang
    )


class _EarlyFlags(argparse.ArgumentParser):
    class Unreadable(Exception):
        pass

    def error(self, message: str) -> NoReturn:
        raise self.Unreadable


_EARLY = _EarlyFlags(prog="bob")
_EARLY.add_argument("--lang")
_EARLY.add_argument("--config")


def _without_help(argv: list[str] | None) -> list[str]:
    tokens = sys.argv[1:] if argv is None else argv
    return [token for token in tokens if token != "-h" and token != "--help"]


def _language(argv: list[str] | None) -> Language:
    """Lido antes do parser completo, para a ajuda já sair no idioma escolhido."""
    try:
        known, _rest = _EARLY.parse_known_args(_without_help(argv))
    except _EarlyFlags.Unreadable:
        return DEFAULT_LANGUAGE
    cwd = Path.cwd()
    return resolve_language(known.lang, _resolve_config(cwd, known.config), cwd)


def _blocked_config(cwd: Path, config: str | None) -> int | None:
    try:
        reject_config_types(_resolve_config(cwd, config), cwd)
        reject_waiver_syntax(cwd)
    except (ConfigError, WaiverError) as exc:
        print(render(reason(exc), DEFAULT_LANGUAGE), file=sys.stderr)
        return CONFIG_OR_TOOL
    return None


def _report_command(cwd: Path, args: argparse.Namespace, lang: Language) -> int:
    try:
        return write_saved_markdown(
            _resolve_out(cwd, args.in_dir),
            _resolve_out(cwd, args.out_file),
            lang,
        )
    except ConfigError as exc:
        print(render(reason(exc), DEFAULT_LANGUAGE), file=sys.stderr)
        return CONFIG_OR_TOOL


def _waive_command(cwd: Path, args: argparse.Namespace, lang: Language) -> int:
    try:
        out = cwd / ".bob"
        target = secret_waiver_id(cwd, out, args.target)
        mutation = not gate_waiver_id(target.strip())
        add_waiver(
            cwd,
            target,
            args.reason,
            waivable_targets(out) if mutation else frozenset(),
            untested_targets(out) if mutation else frozenset(),
        )
    except WaiverError as exc:
        print(render(reason(exc), lang), file=sys.stderr)
        return CONFIG_OR_TOOL
    return 0


def _resolve_out(cwd: Path, raw: str) -> Path:
    out_dir = Path(raw)
    if out_dir.is_absolute():
        return out_dir
    return cwd / out_dir


def _resolve_config(cwd: Path, raw: str | None) -> Path | None:
    if raw is None:
        return None
    path = Path(raw)
    if path.is_absolute():
        return path
    return cwd / path


def _dispatch(
    args: argparse.Namespace,
    cwd: Path,
    out_dir: Path,
    config_path: Path | None,
    lang: Language,
) -> int:
    if args.command == "check":
        return _run_check(args, cwd, out_dir, config_path, lang)
    if args.command == "crap":
        return _run_crap(args, cwd, out_dir, config_path, lang)
    if args.command == "dry":
        return _run_dry(args, cwd, out_dir, config_path, lang)
    if args.command == "deps":
        return _run_deps(args, cwd, out_dir, config_path, lang)
    if args.command == "mutate":
        return _run_mutate(args, cwd, out_dir, config_path, lang)
    raise AssertionError("comando não tratado")


def _run_check(
    args: argparse.Namespace,
    cwd: Path,
    out_dir: Path,
    config_path: Path | None,
    lang: Language,
) -> int:
    gates = [part.strip() for part in args.gates.split(",")] if args.gates else None
    return run_check(
        cwd=cwd,
        base=args.base,
        gates=gates,
        config_path=config_path,
        out_dir=out_dir,
        fmt=args.format,
        reproduce=_reproduce("check", args),
        lang=lang,
        dry_fail=args.dry_fail,
        max_new_clones=args.max_new_clones,
    )


def _run_crap(
    args: argparse.Namespace,
    cwd: Path,
    out_dir: Path,
    config_path: Path | None,
    lang: Language,
) -> int:
    coverage = Path(args.coverage_file) if args.coverage_file else None
    return run_check(
        cwd=cwd,
        base=args.base,
        gates=["crap"],
        config_path=config_path,
        out_dir=out_dir,
        fmt="both",
        threshold=args.threshold,
        coverage_file=coverage,
        reproduce=_reproduce("crap", args),
        lang=lang,
    )


def _run_dry(
    args: argparse.Namespace,
    cwd: Path,
    out_dir: Path,
    config_path: Path | None,
    lang: Language,
) -> int:
    return run_check(
        cwd=cwd,
        base=args.base,
        gates=["dry"],
        config_path=config_path,
        out_dir=out_dir,
        fmt="both",
        reproduce=_reproduce("dry", args),
        lang=lang,
        dry_fail=args.dry_fail,
        max_new_clones=args.max_new_clones,
    )


def _run_deps(
    args: argparse.Namespace,
    cwd: Path,
    out_dir: Path,
    config_path: Path | None,
    lang: Language,
) -> int:
    return run_check(
        cwd=cwd,
        base=args.base,
        gates=["deps"],
        config_path=config_path,
        out_dir=out_dir,
        fmt="both",
        reproduce=_reproduce("deps", args),
        lang=lang,
    )


def _run_mutate(
    args: argparse.Namespace,
    cwd: Path,
    out_dir: Path,
    config_path: Path | None,
    lang: Language,
) -> int:
    with since_last_run(args.since_last_run):
        return run_check(
            cwd=cwd,
            base=args.base,
            gates=["mutate"],
            config_path=config_path,
            out_dir=out_dir,
            fmt="both",
            max_workers=args.max_workers,
            reproduce=_reproduce("mutate", args),
            lang=lang,
        )


def _reproduce(command: str, args: argparse.Namespace) -> str:
    parts = ["bob", command]
    _append_flag(parts, "--base", getattr(args, "base", None))
    _append_flag(parts, "--gates", getattr(args, "gates", None))
    _append_flag(parts, "--config", getattr(args, "config", None))
    _append_flag(parts, "--out", getattr(args, "out", None), skip={".bob/", ".bob"})
    _append_flag(parts, "--format", getattr(args, "format", None), skip={"both"})
    _append_flag(parts, "--threshold", getattr(args, "threshold", None))
    _append_flag(parts, "--coverage-file", getattr(args, "coverage_file", None))
    _append_flag(parts, "--max-workers", getattr(args, "max_workers", None))
    if vars(args).get("since_last_run") is True:
        parts.append("--since-last-run")
    if vars(args).get("dry_fail") is True:
        parts.append("--dry-fail")
    _append_flag(parts, "--max-new-clones", getattr(args, "max_new_clones", None))
    return " ".join(parts)


def _append_flag(
    parts: list[str],
    flag: str,
    value: object,
    skip: set[object] | None = None,
) -> None:
    if value is None or (skip is not None and value in skip):
        return
    parts.extend([flag, str(value)])


if __name__ == "__main__":
    sys.exit(main())
