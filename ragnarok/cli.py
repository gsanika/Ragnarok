import argparse
import json
import os
import sys
import time

from . import __version__
from .config import Config
from .llm import OllamaError


def _interactive_approval(skill: str, args: dict) -> bool:
    return input(f"\n  Allow '{skill}' with {json.dumps(args)[:200]}? [y/N] ").strip().lower() == "y"


def _runtime(interactive=False, role="assistant", offline=False):
    from .memory import HashEmbedder
    from .runtime import Runtime
    emb = HashEmbedder() if offline else None
    return Runtime(Config(), role=role, embedder=emb, interactive_approval=_interactive_approval if interactive else None)


def _doctor() -> int:
    import os
    import stat
    from .llm import OllamaClient
    from .sandbox import docker_available
    cfg, bad = Config(), 0
    print(f"  Ragnarok v{__version__}")
    print(f"  data folder: {cfg.data_dir.resolve()}   (commands only see the data folder of the folder you run them from, unless RAGNAROK_HOME is set)")
    def line(ok, msg, hint=""):
        nonlocal bad
        bad += 0 if ok else 1
        print(("  ok   " if ok else "  FAIL ") + msg + ("" if ok or not hint else f"\n         -> {hint}"))
    st = OllamaClient(cfg).status()
    line(st["reachable"], f"Ollama reachable at {cfg.ollama_url}", "run `ollama serve`")
    if st["reachable"]:
        line(st.get("chat_model_ok"), f"chat model {cfg.chat_model}", f"ollama pull {cfg.chat_model}")
        line(st.get("embed_model_ok"), f"embedding model {cfg.embed_model}", f"ollama pull {cfg.embed_model}")
    try:
        cfg.data_dir.mkdir(parents=True, exist_ok=True); t = cfg.data_dir / ".w"; t.write_text("x"); t.unlink()
        line(True, f"data dir writable ({cfg.data_dir.resolve()})")
    except OSError as e:
        line(False, "data dir writable", str(e))
    kf = cfg.data_dir / "key.bin"
    if os.environ.get("RAGNAROK_PASSPHRASE"):
        line(True, "memory key derived from RAGNAROK_PASSPHRASE")
    elif kf.exists():
        if os.name == "nt":
            try:
                os.chmod(kf, 0o600)
            except OSError:
                pass
            line(True, "key file protected on this Windows account", str(kf))
        else:
            line(not (kf.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO)), "key file permissions are private", f"chmod 600 {kf}")
    else:
        print("  info key file will be created on first run (back it up, or set RAGNAROK_PASSPHRASE)")
    from .integrations import smtp_settings
    s = smtp_settings(cfg.data_dir)
    if s:
        print(f"  ok   email sending is set up ({s['user']})")
    elif (cfg.data_dir / "credentials.enc").exists():
        print("  FAIL a saved email login exists but cannot be read (different RAGNAROK_PASSPHRASE or key file?)"); bad += 1
    else:
        print("  info email not set up in this data folder: run `ragnarok setup-email` here once")
    print("  " + ("ok   " if docker_available() else "info ") + "docker " + ("available: sandbox will use it (no network)" if docker_available() else "not available: sandbox uses process limits only"))
    try:
        import numpy  # noqa: F401
        print("  ok   numpy installed (fast recall)")
    except ImportError:
        print("  info numpy missing: `pip install numpy` for faster recall on large memories")
    print("\nAll good." if not bad else f"\n{bad} problem(s) found.")
    return 1 if bad else 0


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="ragnarok", description="Sovereign, always-on personal AI agent (local Ollama only).")
    p.add_argument("--role", default="assistant", choices=["viewer", "assistant", "admin"])
    p.add_argument("--offline-embeddings", action="store_true", help="use the built-in hash embedder instead of Ollama embeddings")
    p.add_argument("--version", action="version", version=f"ragnarok {__version__}")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("chat", help="interactive chat (default)")
    vo = sub.add_parser("voice", help="talk to Ragnarok and let it run tasks on this laptop")
    vo.add_argument("--wake", action="store_true", help="hands-free: act only on speech starting with 'Ragnarok'")
    vo.add_argument("--text", action="store_true", help="type instead of speaking (no microphone needed)")
    vo.add_argument("--whisper", default="base", help="Whisper size: tiny, base, small, medium")
    vo.add_argument("--language", default="en", help="spoken language code, or 'auto'")
    d = sub.add_parser("do", help="plan and execute a multi-step goal"); d.add_argument("goal")
    sub.add_parser("brief", help="print the morning brief")
    dm = sub.add_parser("daemon", help="always-on mode: triggers, daily brief, memory maintenance")
    dm.add_argument("--ui", action="store_true", help="also serve the web UI"); dm.add_argument("--watch-email", action="store_true", help="triage NEW unread email as it arrives"); dm.add_argument("--port", type=int, default=8765)
    dm.add_argument("--poll", type=float, default=5.0); dm.add_argument("--brief-at", default="08:00"); dm.add_argument("--maintenance-at", default="03:00")
    u = sub.add_parser("ui", help="local web UI (memory, approvals, chat, log)"); u.add_argument("--port", type=int, default=8765)
    m = sub.add_parser("memory", help="view / edit / export / delete memories")
    ms = m.add_subparsers(dest="mcmd", required=True)
    ms.add_parser("list"); a = ms.add_parser("add"); a.add_argument("text")
    e = ms.add_parser("edit"); e.add_argument("id", type=int); e.add_argument("text")
    x = ms.add_parser("delete"); x.add_argument("id", type=int)
    ms.add_parser("export"); ms.add_parser("consolidate"); ms.add_parser("forget")
    w = ms.add_parser("wipe"); w.add_argument("--yes", action="store_true")
    ap = sub.add_parser("approvals", help="pending risky-action approvals")
    aps = ap.add_subparsers(dest="acmd", required=True)
    aps.add_parser("list"); g = aps.add_parser("grant"); g.add_argument("id"); r = aps.add_parser("reject"); r.add_argument("id")
    c = sub.add_parser("connect", help="sign in to your Google or Microsoft account (opt-in)"); c.add_argument("provider", choices=["google", "microsoft"])
    dc = sub.add_parser("disconnect", help="forget a connected account"); dc.add_argument("provider", choices=["google", "microsoft"])
    sub.add_parser("connections", help="show connected accounts")
    se = sub.add_parser("setup-email", help="save your email login once (encrypted) so sending works in every terminal")
    se.add_argument("--host", default="smtp.gmail.com"); se.add_argument("--port", type=int, default=465); se.add_argument("--user", default="")
    mt = sub.add_parser("mailtest", help="send a test email to yourself using the SMTP_* settings"); mt.add_argument("--to", default="")
    stp = sub.add_parser("selftest", help="check every integration for real on this machine (non-destructive)")
    stp.add_argument("--send-mail", action="store_true", help="also send one real test email to yourself")
    stp.add_argument("--model", action="store_true", help="also check that your Ollama model calls the right tools (takes a few minutes)")
    sub.add_parser("reset-chat", help="forget the saved conversation (long-term memory stays); stop the daemon first")
    sub.add_parser("doctor", help="check Ollama, models, key file, sandbox and optional extras")
    b = sub.add_parser("bench", help="benchmark the non-functional requirements"); b.add_argument("--ollama", action="store_true"); b.add_argument("--facts", type=int, default=2000)
    args = p.parse_args(argv)
    cmd = args.cmd or "chat"

    if cmd == "bench":
        from . import bench
        emb = None
        if args.ollama:
            from .llm import OllamaClient
            emb = OllamaClient()
        print(bench.report(bench.run(emb, n_facts=args.facts, out=Config().data_dir / "bench.json"))); return

    if cmd in ("connect", "disconnect", "connections"):
        from .cloud import oauth
        from .crypto import Vault
        cfg = Config(); store = oauth.TokenStore(cfg.data_dir, Vault(cfg.data_dir))
        try:
            if cmd == "connect":
                (oauth.connect_google if args.provider == "google" else oauth.connect_microsoft)(store)
                print(f"{args.provider} connected. Restart the daemon so the new skills load.")
            elif cmd == "disconnect":
                print("disconnected" if store.remove(args.provider) else "was not connected")
            else:
                print("connected:", ", ".join(store.connected()) or "none (everything is local-only)")
        except oauth.AuthError as e:
            print(f"ragnarok: {e}", file=sys.stderr); sys.exit(1)
        return

    if cmd in ("mailtest", "setup-email"):
        from .integrations import register_integrations, smtp_settings
        from .skills import SkillRegistry
        cfg = Config()
        if cmd == "setup-email":
            import getpass
            from .credentials import CredentialStore
            user = args.user or input("Email address: ").strip()
            pw = getpass.getpass("App password (typing is hidden): ")
            if "gmail" in args.host:
                pw = pw.replace(" ", "")              # Google shows app passwords in 4-letter groups
            if not user or not pw:
                print("Cancelled."); sys.exit(1)
            CredentialStore(cfg.data_dir).put("smtp", {"host": args.host, "port": args.port, "user": user, "password": pw})
            print(f"Saved (encrypted) in {cfg.data_dir.resolve()}. Run Ragnarok from this same folder, or pin it (see README).\nSending a test email to yourself...")
            to = user
        else:
            s = smtp_settings(cfg.data_dir)
            to = args.to or (s or {}).get("user", "")
        r = SkillRegistry(); register_integrations(r, cfg.data_dir)
        out = r.get("send_email").func(to, "Ragnarok test", "Hello from Ragnarok. If you can read this, email sending works.") if to else \
            "error: SMTP not configured. Run `ragnarok setup-email` once."
        print(out); sys.exit(0 if out.startswith("sent") else 1)

    if cmd == "selftest":
        from . import selftest as st
        cfg = Config()
        print(f"Ragnarok v{__version__} selftest. Data folder: {cfg.data_dir.resolve()}\n")
        checks = st.integration_checks(cfg.data_dir, send_mail=args.send_mail)
        print(st.render(checks))
        if args.model:
            print(f"\nModel check ({cfg.chat_model}): one model call per prompt, this can take a few minutes on a slow machine...")
            mc = st.model_checks()
            print(st.render(mc))
            if len(mc) > 1:
                good = sum(c.status == st.PASS for c in mc)
                print(f"\nThe model picked the right tool with correct arguments in {good}/{len(mc)} cases."
                      + ("" if good >= len(mc) - 1 else " Expect misses below that: try a larger model such as qwen2.5:7b or llama3.1:8b (set RAGNAROK_CHAT_MODEL)."))
            checks += mc
        print("\n" + st.summary(checks))
        sys.exit(1 if any(c.status == st.FAIL for c in checks) else 0)

    if cmd == "reset-chat":
        cfg, n = Config(), 0
        for f in ("state.json", "state_subtask.json"):
            p_ = cfg.data_dir / f
            if p_.exists():
                p_.unlink(); n += 1
        print(f"Conversation cleared ({n} file(s)). Long-term memory is untouched. Start Ragnarok again.")
        return

    if cmd == "doctor":
        sys.exit(_doctor())

    rt = None
    try:
        rt = _runtime(interactive=cmd in ("chat", "do", "voice"), role=args.role, offline=args.offline_embeddings)
        rt.agent.background_learning = cmd in ("chat", "voice", "ui", "daemon")
        if cmd == "chat":
            print(f"Ragnarok v{__version__} ready (model: {rt.config.chat_model}, role: {rt.policy.role}, data: {rt.config.data_dir.resolve()}). Ctrl-D to quit.")
            try:
                while True:
                    t = input("you> ").strip()
                    if not t:
                        continue
                    try:
                        print("ragnarok>", rt.chat(t))
                    except OllamaError as e:      # keep the session alive; user can start Ollama and retry
                        print(f"ragnarok: {e}")
            except (EOFError, KeyboardInterrupt):
                print()
        elif cmd == "voice":
            from .voice import VoiceAgent, make_listener, make_speaker
            if args.text:
                listen, speak = (lambda: input("you (type)> ")), (lambda t: print(f"ragnarok> {t}"))
            else:
                lang = None if args.language == "auto" else args.language
                listen = make_listener(args.whisper, push_to_talk=not args.wake, language=lang)
                speak = make_speaker()
            agent = VoiceAgent(rt, listen, speak)
            rt.approve = rt.agent.approve = agent.confirm      # risky actions are confirmed aloud or typed
            agent.run(wake_word=args.wake)
        elif cmd == "do":
            print(rt.do(args.goal))
        elif cmd == "brief":
            print(rt.brief())
        elif cmd == "daemon":
            rt.start_daemon(args.poll, args.brief_at, args.maintenance_at, watch_email=args.watch_email)
            print(f"Ragnarok v{__version__} daemon running. Data folder: {rt.config.data_dir.resolve()}\nCtrl-C to stop. Notifications: {rt.config.data_dir / 'notifications.jsonl'}")
            if args.ui:
                from .server import serve
                serve(rt, args.port)
            else:
                try:
                    while True: time.sleep(3600)
                except KeyboardInterrupt:
                    pass
        elif cmd == "ui":
            from .server import serve
            serve(rt, args.port)
        elif cmd == "memory":
            mm = rt.memory
            if args.mcmd == "list":
                for f in rt.store.facts(): print(f"#{f.id} [{f.importance:.2f}, used {f.uses}x] {f.text}")
            elif args.mcmd == "add": print("id", mm.remember(args.text, 0.7, "user"))
            elif args.mcmd == "edit": mm.edit(args.id, args.text)
            elif args.mcmd == "delete": print("deleted" if mm.delete(args.id) else "not found")
            elif args.mcmd == "export": print(json.dumps(mm.export(), indent=2, ensure_ascii=False))
            elif args.mcmd == "consolidate": print("new facts:", mm.consolidate(rt.llm))
            elif args.mcmd == "forget": print(mm.forget())
            elif args.mcmd == "wipe":
                if args.yes or input("Type WIPE to erase all memory: ") == "WIPE":
                    mm.wipe(); print("memory erased")
        elif cmd == "approvals":
            if args.acmd == "list":
                for x in rt.approvals.pending(): print(x["id"], x["skill"], json.dumps(x["args"]))
            elif args.acmd == "grant": print(rt.run_approval(args.id))
            else: print(rt.approvals.reject(args.id))
    except OllamaError as e:
        print(f"\nragnarok: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        if rt is not None:
            rt.close()


if __name__ == "__main__":
    main(sys.argv[1:])
