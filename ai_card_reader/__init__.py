"""StepSpeak: reads your cards aloud during review with a natural voice that runs on this
computer: free, offline, no account. It can also put the readings on your iPhone and iPad.

Card text is first put into spoken form (so "t(9;22)" and "↑ Ca2+" are said the way a physician
would say them), each word is looked up in a pronunciation dictionary with about 3,300 medical
terms added, and the audio is cached on disk.
Settings: Tools > Add-ons > StepSpeak > Config.  Menu: Tools > StepSpeak."""

try:
    from aqt import mw
except ImportError:  # running the tests outside Anki
    mw = None

if mw is not None:
    from . import main
