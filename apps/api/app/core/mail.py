"""Mail conventions shared by ingestion and delivery."""

# Set on every digest the system sends; incoming mail carrying it is a loop.
DIGEST_HEADER = "X-Email-Digest-Agent"
