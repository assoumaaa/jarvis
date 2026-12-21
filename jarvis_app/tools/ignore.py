"""Staying out of talk that wasn't for him. His name alone wakes him, so "I'm working on Jarvis" does too."""


def create(jarvis):
    def ignore() -> None:
        """Say nothing and go back to sleep, when what you heard clearly wasn't meant for you: the user mentions
        you to someone else, is dictating or on a call, or it's a TV or video. Never for a request, a question or
        a greeting to you, however garbled."""
        jarvis.sleep()

    return ignore
