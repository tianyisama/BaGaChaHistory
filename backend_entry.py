from pathlib import Path
import sys
import traceback

from runtime_paths import APP_ROOT


if __name__ == '__main__':
    try:
        if '--security-cookie' in sys.argv:
            import security_worker
            security_worker.main()
            raise SystemExit(0)
        if '--session-only' in sys.argv:
            import session_capture
            raise SystemExit(session_capture.main())
        if '--apply-update' in sys.argv:
            from software_update import apply_manifest
            apply_manifest(sys.argv[sys.argv.index('--apply-update') + 1])
            raise SystemExit(0)
        if '--capture-only' in sys.argv:
            import ba_gacha
            raise SystemExit(ba_gacha.main())
        import app
        app.main()
    except Exception:
        folder = APP_ROOT / 'work'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'backend-error.log').write_text(traceback.format_exc(), encoding='utf-8')
        raise
