import ast
import sys
import time
import inspect
from contextlib import contextmanager
from datetime import date
from typing import Tuple, Optional, Any, List
import polars as pl

from backtester.policies.base import (
    OrderAction,
    DoNothingAction,
    CloseLegAction,
    OpenLegAction,
    RollLegAction,
    CloseTradeAction,
    RollTradeAction,
    AdjustmentPolicy,
    SizingPolicy,
    FilterPolicy
)

# Safe builtins whitelist
SAFE_BUILTINS = {
    "__build_class__": __build_class__,
    "abs": abs,
    "min": min,
    "max": max,
    "round": round,
    "len": len,
    "range": range,
    "int": int,
    "float": float,
    "str": str,
    "bool": bool,
    "list": list,
    "dict": dict,
    "set": set,
    "tuple": tuple,
    "enumerate": enumerate,
    "zip": zip,
    "isinstance": isinstance,
    "issubclass": issubclass,
    "print": lambda *args, **kwargs: None,  # no-op logger
}

ALLOWED_POLICY_MODULES = frozenset({
    "math", "datetime", "typing", "polars", "dataclasses",
})

FORBIDDEN_CALL_NAMES = {
    "eval", "exec", "compile", "__import__", "open", "input",
    "globals", "locals", "vars", "breakpoint", "getattr", "setattr", "delattr"
}

FORBIDDEN_MODULE_STRINGS = {
    "os", "sys", "subprocess", "socket", "requests", "urllib", "shutil",
    "pathlib", "importlib", "builtins", "signal", "threading", "multiprocessing"
}

class PreFlightValidationError(Exception):
    pass

class PreFlightValidator:
    """
    Validates, type-checks, and smoke-tests agent-generated Python policies
    in an isolated time-bounded sandbox before allowing them into the backtest engine.
    """

    DEFAULT_TIMEOUT_SEC = 0.5

    @classmethod
    @contextmanager
    def _execution_timeout(cls, timeout_sec: float):
        """
        Thread-safe execution deadline guard using `sys.settrace`.
        Terminates infinite loops or runaway code inside `compile_policy` / smoke tests
        across any worker thread without requiring main-thread signals.
        """
        if timeout_sec is None or timeout_sec <= 0:
            yield
            return

        prev_trace = sys.gettrace()
        deadline = time.monotonic() + timeout_sec

        def _trace_guard(frame, event, arg):
            if time.monotonic() > deadline:
                raise PreFlightValidationError(
                    f"Policy execution timed out (exceeded {timeout_sec:.2f}s limit)."
                )
            return _trace_guard

        sys.settrace(_trace_guard)
        try:
            yield
        finally:
            sys.settrace(prev_trace)

    @classmethod
    def validate_code_ast(cls, code: str) -> None:
        """Parses AST and blocks unsafe imports, file access, and arbitrary code execution."""
        try:
            tree = ast.parse(code)
        except SyntaxError as e:
            raise PreFlightValidationError(f"Syntax error in policy code: {e}")

        for node in ast.walk(tree):
            # Check imports
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                module_names = []
                if isinstance(node, ast.Import):
                    module_names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    module_names = [node.module]

                for mod in module_names:
                    root_mod = mod.split(".")[0]
                    if root_mod in FORBIDDEN_MODULE_STRINGS:
                        raise PreFlightValidationError(f"Forbidden module import: '{mod}'")
                    if root_mod == "backtester":
                        if mod not in {"backtester.policies", "backtester.policies.base"}:
                            raise PreFlightValidationError(f"Unauthorized module import: '{mod}'")
                        if isinstance(node, ast.ImportFrom):
                            imported_names = {alias.name for alias in node.names}
                            if imported_names & {"sandbox", "PreFlightValidator", "PreFlightValidationError"}:
                                raise PreFlightValidationError(f"Unauthorized import from '{mod}'")
                    elif root_mod not in ALLOWED_POLICY_MODULES:
                        raise PreFlightValidationError(f"Unauthorized module import: '{mod}'")

            # Check calls
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALL_NAMES:
                    raise PreFlightValidationError(f"Forbidden function call: '{node.func.id}()'")

            # Check dunder attribute traversal (prevent sandbox escape via __class__, __subclasses__, etc.)
            if isinstance(node, ast.Attribute):
                if node.attr.startswith("__") and node.attr.endswith("__"):
                    raise PreFlightValidationError(f"Forbidden dunder attribute access: '{node.attr}'")

    @classmethod
    def compile_policy(cls, code: str) -> Any:
        """Compiles code in a restricted namespace and returns the instantiated policy."""
        cls.validate_code_ast(code)

        import math
        import datetime
        import dataclasses

        namespace = {
            "__builtins__": SAFE_BUILTINS,
            "__name__": "<agent_policy>",
            "math": math,
            "datetime": datetime,
            "date": datetime.date,
            "pl": pl,
            "dataclasses": dataclasses,
            # Order Actions
            "OrderAction": OrderAction,
            "DoNothingAction": DoNothingAction,
            "CloseLegAction": CloseLegAction,
            "OpenLegAction": OpenLegAction,
            "RollLegAction": RollLegAction,
            "CloseTradeAction": CloseTradeAction,
            "RollTradeAction": RollTradeAction,
            # Protocols
            "AdjustmentPolicy": AdjustmentPolicy,
            "SizingPolicy": SizingPolicy,
            "FilterPolicy": FilterPolicy,
        }

        try:
            compiled = compile(code, "<agent_policy>", "exec")
            exec(compiled, namespace)
        except PreFlightValidationError:
            raise
        except Exception as e:
            raise PreFlightValidationError(f"Execution failed during policy compilation: {e}")

        # Find classes defined in the script
        candidates = []
        for name, obj in namespace.items():
            if isinstance(obj, type) and obj.__module__ == "<agent_policy>":
                candidates.append(obj)

        if not candidates:
            raise PreFlightValidationError("No policy class found in generated code.")

        # Pick the main class (first one or one implementing a known method)
        policy_cls = candidates[0]
        try:
            instance = policy_cls()
        except PreFlightValidationError:
            raise
        except Exception as e:
            raise PreFlightValidationError(f"Failed to instantiate policy class '{policy_cls.__name__}': {e}")

        return instance

    @classmethod
    def smoke_test_instance(cls, policy: Any) -> None:
        """Executes a 10ms synthetic test against dummy market and trade state."""
        # Check AdjustmentPolicy
        if hasattr(policy, "evaluate"):
            cls._smoke_test_adjustment_policy(policy)
        elif hasattr(policy, "calculate_contracts"):
            cls._smoke_test_sizing_policy(policy)
        elif hasattr(policy, "allow_entry"):
            cls._smoke_test_filter_policy(policy)
        else:
            raise PreFlightValidationError(
                "Policy must implement at least one protocol method: 'evaluate', 'calculate_contracts', or 'allow_entry'."
            )

    @classmethod
    def _smoke_test_adjustment_policy(cls, policy: Any) -> None:
        # Mock Leg
        class MockLeg:
            def __init__(self, action, opt_type, strike, expire_date, delta):
                self.action = action
                self.option_type = opt_type
                self.strike = strike
                self.expire_date = expire_date
                self.delta = delta
                self.entry_price = 4.0
                self.current_price = 3.5
                self.contracts = 1

        # Mock Trade
        class MockTrade:
            def __init__(self):
                self.id = "T_SMOKE_1"
                self.legs = [
                    MockLeg("SELL", "P", 4000.0, date(2023, 11, 3), -0.28),
                    MockLeg("BUY", "P", 3950.0, date(2023, 11, 3), -0.12),
                ]
                self.initial_net_premium = 200.0
                self.underlying_last = 4100.0

            def get_m2m_pnl(self):
                return 50.0

            def get_dte(self, quote_date):
                return 21

        mock_trade = MockTrade()
        mock_chain = pl.DataFrame({
            "quote_date": [date(2023, 10, 13)],
            "expire_date": [date(2023, 11, 3)],
            "strike": [4000.0],
            "option_type": ["P"],
            "bid": [3.4],
            "ask": [3.6],
            "delta": [-0.28],
            "dte": [21.0]
        })
        mock_market = {"vix": 18.5, "vix3m": 20.5, "vix_ratio": 18.5 / 20.5, "underlying_last": 4100.0}

        # Test normal evaluation
        try:
            actions = policy.evaluate(mock_trade, date(2023, 10, 13), mock_chain, mock_market)
        except PreFlightValidationError:
            raise
        except Exception as e:
            raise PreFlightValidationError(f"Smoke test failed during evaluate(): {e}")

        if not isinstance(actions, list):
            raise PreFlightValidationError(f"evaluate() must return a list of OrderAction instances, got {type(actions)}")

        for action in actions:
            if not isinstance(action, OrderAction):
                raise PreFlightValidationError(f"Returned item {action} is not an OrderAction instance.")

        # Test edge case: empty chain DataFrame
        empty_chain = pl.DataFrame(schema=mock_chain.schema)
        try:
            edge_actions = policy.evaluate(mock_trade, date(2023, 10, 13), empty_chain, mock_market)
            if not isinstance(edge_actions, list):
                raise PreFlightValidationError("evaluate() failed on empty option chain DataFrame.")
        except PreFlightValidationError:
            raise
        except Exception as e:
            raise PreFlightValidationError(f"Policy crashed on empty option chain: {e}")

    @classmethod
    def _smoke_test_sizing_policy(cls, policy: Any) -> None:
        class MockPortfolio:
            def get_total_equity(self):
                return 100000.0

        portfolio = MockPortfolio()
        setup = {"risk_per_contract": 250.0}
        market = {"vix": 22.0, "vix3m": 24.0, "vix_ratio": 22.0 / 24.0}

        try:
            contracts = policy.calculate_contracts(portfolio, setup, market)
        except PreFlightValidationError:
            raise
        except Exception as e:
            raise PreFlightValidationError(f"Smoke test failed during calculate_contracts(): {e}")

        if not isinstance(contracts, int) or contracts < 1:
            raise PreFlightValidationError(f"calculate_contracts() must return an integer >= 1, got {contracts}")

    @classmethod
    def _smoke_test_filter_policy(cls, policy: Any) -> None:
        try:
            allowed = policy.allow_entry(date(2023, 10, 13), {"vix": 20.0, "vix3m": 22.0, "vix_ratio": 20.0 / 22.0, "underlying_last": 4200.0})
        except PreFlightValidationError:
            raise
        except Exception as e:
            raise PreFlightValidationError(f"Smoke test failed during allow_entry(): {e}")

        if not isinstance(allowed, bool):
            raise PreFlightValidationError(f"allow_entry() must return a boolean, got {type(allowed)}")

    @classmethod
    def validate(cls, code: str, timeout_sec: float = DEFAULT_TIMEOUT_SEC) -> Tuple[bool, str, Optional[Any]]:
        """
        Main entry point for agent rule validation.
        Returns: (is_valid: bool, message: str, policy_instance: Optional[Any])
        """
        try:
            with cls._execution_timeout(timeout_sec):
                instance = cls.compile_policy(code)
                cls.smoke_test_instance(instance)
            return True, "Policy code passed all syntax, security, and smoke tests.", instance
        except PreFlightValidationError as e:
            return False, str(e), None
        except Exception as e:
            return False, f"Unexpected error during pre-flight check: {e}", None
