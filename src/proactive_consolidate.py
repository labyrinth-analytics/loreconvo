"""Background runner for proactive session consolidation (SH-12693 r5).

Dispatched by auto_save.py SessionEnd hook when signal/message thresholds are met.
Evaluates gating conditions and performs consolidation if appropriate.

Arguments:
    --signals INT: Number of signals (decisions + open_questions) [1, 10000]
    --messages INT: Number of messages in transcript [1, 100000]
    --project STR: Project identifier
    --surface STR: Surface identifier (code/cowork/chat)

Environment Variables:
    LORECONVO_DB: Path to sessions.db (default: ~/.loreconvo/sessions.db)

Logging:
    RotatingFileHandler to ~/.loreconvo/consolidate.log (10MB, 1 backup)
    Exits 0 always (never fails parent save).
"""

import sys
import argparse
import logging
import logging.handlers
import os
import subprocess
from pathlib import Path

_LOG_PATH = Path.home() / ".loreconvo" / "consolidate.log"


def _setup_logging():
    """Setup rotating file logger."""
    _LOG_PATH.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("loreconvo.consolidation.proactive")
    logger.setLevel(logging.INFO)

    # Avoid duplicate handlers
    if not logger.handlers:
        handler = logging.handlers.RotatingFileHandler(
            str(_LOG_PATH), maxBytes=10*1024*1024, backupCount=1, encoding="utf-8"
        )
        formatter = logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
        handler.setFormatter(formatter)
        os.chmod(_LOG_PATH, 0o600)
        logger.addHandler(handler)

    return logger


def _parse_arguments():
    """Parse and validate command-line arguments."""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--signals", type=int, required=True)
    parser.add_argument("--messages", type=int, required=True)
    parser.add_argument("--project", type=str, required=True)
    parser.add_argument("--surface", type=str, required=True)
    parser.add_argument("--summarize-session", default=None)
    parser.add_argument("--summarize-transcript", default=None)

    args, _ = parser.parse_known_args()

    return args


def _summarize_first(args):
    """Run the session summary to completion. It rewrites the session, which
    retires digests, so it has to finish before the digest is written."""
    if not args.summarize_session:
        return
    command = [sys.executable, str(Path(__file__).with_name("session_summarizer.py")),
               args.summarize_session]
    if args.summarize_transcript:
        command.append(args.summarize_transcript)
    subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _check_ranges(args):
    if not (1 <= args.signals <= 10000):
        raise ValueError(f"--signals out of range [1, 10000]: {args.signals}")
    if not (1 <= args.messages <= 100000):
        raise ValueError(f"--messages out of range [1, 100000]: {args.messages}")


def main():
    """Main execution."""
    logger = _setup_logging()

    try:
        args = _parse_arguments()
        _summarize_first(args)
        _check_ranges(args)

        # Imported only now, so a broken install cannot cost the summary above.
        # Started by path from the SessionEnd hook, so this file's own folder is
        # on sys.path: src/ in the repo, loreconvo/ in the plugin (SH-109618).
        from core.config import Config
        from core.consolidation import (
            HeuristicConsolidator, ProactiveTrigger, check_proactive_consolidation,
        )
        from core.database import SessionDatabase
        from core.storage_core import project_key

        gate_logger = logging.getLogger(check_proactive_consolidation.__module__)
        gate_logger.setLevel(logging.INFO)
        for handler in logger.handlers:
            gate_logger.addHandler(handler)  # why a session was skipped

        config = Config()  # reads LORECONVO_DB
        is_pro = config.is_pro
        db = SessionDatabase(config=config)
        try:
            trigger = check_proactive_consolidation(
                # the hook passes the folder name; sessions are stored normalized
                project=project_key(args.project),
                surface=args.surface,
                source="session",  # SessionEnd hook source is always 'session'
                is_pro=is_pro,
                message_count=args.messages,
                signal_count=args.signals,
                db=db.conn,
            )

            # If gates passed, perform consolidation
            if isinstance(trigger, ProactiveTrigger):
                logger.info(f"Proactive consolidation triggered: {trigger.project}/{trigger.surface} "
                           f"({trigger.signal_count} signals, {trigger.message_count} messages)")

                result = HeuristicConsolidator(lore_dir=str(Path(config.db_path).parent)).consolidate(
                    project=trigger.project,
                    surface=trigger.surface,
                    db=db,
                    max_sessions=25,
                    mode="heuristic",
                    is_pro=is_pro,
                    trigger="proactive_signal_threshold",
                )
                logger.info(f"Proactive consolidation finished: {result.get('status')}")
        finally:
            db.close()

    except Exception as e:
        logger.exception(f"Proactive consolidation runner error: {e}")

    # Always exit 0 - never fail the parent save operation
    sys.exit(0)


if __name__ == "__main__":
    main()
