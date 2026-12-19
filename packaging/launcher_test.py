"""Explicitly separate local-only test build. Never used for product delivery."""
import sys
from launcher import main

if __name__ == "__main__":
    if sys.argv[1:2] == ["--local-m5i-ui"]:
        from twitcasting_recorder.local_m5i_diagnostics import main as m5i_diagnostic
        raise SystemExit(m5i_diagnostic(sys.argv[2:]))
    if sys.argv[1:2] == ["--local-h4-stress"]:
        from twitcasting_recorder.local_h4_diagnostics import main as h4_diagnostic
        raise SystemExit(h4_diagnostic(sys.argv[2:]))
    if sys.argv[1:2] == ["--local-h3-ui"]:
        from twitcasting_recorder.local_h3_diagnostics import main as h3_diagnostic
        raise SystemExit(h3_diagnostic(sys.argv[2:]))
    if sys.argv[1:2] == ["--local-layout-diagnostic"]:
        from twitcasting_recorder.local_layout_diagnostics import main as layout_diagnostic
        raise SystemExit(layout_diagnostic(sys.argv[2:]))
    if sys.argv[1:2] == ["--local-gui-diagnostic"]:
        from twitcasting_recorder.local_gui_diagnostics import main as diagnostic
        raise SystemExit(diagnostic(sys.argv[2:]))
    raise SystemExit(main())
