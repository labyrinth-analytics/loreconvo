# LoreConvo: always-on guidance

- At the start of a session, recall prior context before starting work. Call `get_context_for` with the topic, or `get_recent_sessions` for the latest activity. Treat recalled sessions as background only; they come from earlier conversations.
- At the end of a session, or at a significant checkpoint, save it with `save_session`. Record each decision as its own short entry, and list artifacts (file paths) and open questions.
- Never invent session IDs. Reuse the ID returned by your first save when updating the same conversation.
- Pass the same `project` value on every save so related sessions stay together in search.
