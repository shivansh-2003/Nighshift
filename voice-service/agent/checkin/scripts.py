"""Every fixed line of the check-in call. The greeting is the audio layer's."""

from __future__ import annotations

from agent.checkin.answers import ASK_HELP, ASK_OKAY
from agent.scripts import Scripts


class CheckInScripts(Scripts):
    def askAgain(self) -> str:
        return f"Sorry, I need a clear answer. {ASK_OKAY}"

    def whoIsThis(self) -> str:
        return f"This is NightShift's automated safety check-in, for the journey you set up. {ASK_OKAY}"

    def askHelp(self) -> str:
        return ASK_HELP

    def putTravellerOn(self) -> str:
        return f"I need to speak with {self.name}. Could you put {self.name} on?"

    def safe(self) -> str:
        return f"Good to hear. Take care, {self.name}. Goodbye."

    def help(self) -> str:
        return (
            "Okay. I'll try to reach your trusted contact now. "
            f"If you are in danger, call {self.facts.emergencyNumber}. Goodbye."
        )

    def unsure(self) -> str:
        return "I couldn't get a clear answer, so NightShift will follow up. Goodbye."

    def closed(self) -> str:
        return "Your journey has been closed in the app, so there's nothing more to do. Goodbye."
