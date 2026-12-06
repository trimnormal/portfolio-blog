"""AgentCore Runtime entry point (zip root): starts the WebSocket server on port 8080."""

import logging

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

from household_agent.main import app  # noqa: E402

if __name__ == "__main__":
    app.run()
