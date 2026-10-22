"""Local script to perform first-time Google Calendar OAuth authorization.

This script uses the existing authentication helper to launch an interactive
browser-based OAuth flow and save the resulting token to the configured path.
"""

import logging
import sys
from pathlib import Path

# Ensure the repository root is in sys.path to allow importing mcp_servers
# when running the script directly from the root.
root_dir = Path(__file__).resolve().parent.parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

from mcp_servers.calendar_mcp.auth import GoogleCalendarAuthError, get_credentials  # noqa: E402

# Configure basic logging to report progress without leaking secrets
logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


def authorize():
    """Perform interactive Google Calendar authorization."""
    try:
        logger.info("Starting Google Calendar OAuth authorization flow...")
        # allow_interactive=True enables the browser-based flow
        get_credentials(allow_interactive=True)
        logger.info(
            "Authorization successful! Token has been saved to the configured path."
        )
    except GoogleCalendarAuthError as e:
        logger.error("Authorization failed: %s", e)
        sys.exit(1)
    except Exception as e:
        logger.error("An unexpected error occurred: %s", e)
        sys.exit(1)


if __name__ == "__main__":
    authorize()
