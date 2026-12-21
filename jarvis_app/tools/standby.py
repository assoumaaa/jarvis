"""Saying goodbye."""


def create(jarvis):
    def standby():
        """Stop listening until the wake word, when the user says goodbye, stop listening, Jarvis off or
        that's all. Always put a brief goodbye in say: nothing is spoken afterwards."""
        jarvis.sleep()

    return standby
