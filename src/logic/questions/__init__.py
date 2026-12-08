"""The question types (spec: *Question types*). Adding a type means adding one class and registering it here."""

from src.logic.questions.fib import Fib
from src.logic.questions.frq import Frq
from src.logic.questions.mcq import Mcq
from src.logic.questions.msq import Msq
from src.logic.questions.order import Order
from src.logic.questions.slider import Slider

REGISTRY = {"mcq": Mcq(), "msq": Msq(), "frq": Frq(), "slider": Slider(), "order": Order(), "fib": Fib()}
