import re
import ast

ALLOWED_AST_NODES = (
    ast.Expression,
    ast.BoolOp,
    ast.BinOp,
    ast.UnaryOp,
    ast.Compare,
    ast.Call,
    ast.Constant,
    ast.Name,
    ast.Load,
    # Operators
    ast.And,
    ast.Or,
    ast.Not,
    ast.Invert,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
    ast.Pow,
    ast.BitAnd,
    ast.BitOr,
    ast.USub,
    ast.UAdd,
    # Comparisons
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
)

ALLOWED_RULE_FUNCTIONS = {"abs", "min", "max", "round"}


def validate_rule_ast(expr_str: str, original_rule: str = "") -> ast.AST:
    """
    Validates that a rule expression only contains safe arithmetic, boolean,
    and comparison AST nodes. Blocks attribute access, dunder names, subscripts,
    comprehensions, lambdas, and arbitrary function calls before eval().
    """
    try:
        tree = ast.parse(expr_str, mode="eval")
    except SyntaxError as e:
        raise ValueError(f"Invalid syntax in rule '{original_rule or expr_str}': {e}") from e

    for node in ast.walk(tree):
        if not isinstance(node, ALLOWED_AST_NODES):
            raise ValueError(
                f"Disallowed syntax construct '{type(node).__name__}' in rule '{original_rule or expr_str}'"
            )
        if isinstance(node, ast.Name):
            if node.id.startswith("_") or "__" in node.id:
                raise ValueError(f"Disallowed identifier '{node.id}' in rule '{original_rule or expr_str}'")
        elif isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in ALLOWED_RULE_FUNCTIONS:
                func_name = getattr(node.func, "id", type(node.func).__name__)
                raise ValueError(f"Disallowed function call '{func_name}' in rule '{original_rule or expr_str}'")
            if node.keywords:
                raise ValueError(f"Keyword arguments are not allowed in rule '{original_rule or expr_str}'")

    return tree


class PolarsTransformer(ast.NodeTransformer):
    """
    Transforms Python AST to support Polars-compatible expressions.
    - Replaces Python 'and' with BitAnd '&'
    - Replaces Python 'or' with BitOr '|'
    - Replaces Python logical negation 'not' with Invert '~'
    - Splits chained comparisons (a < b < c) into parenthesized BitAnd expressions ((a < b) & (b < c))
    """
    def visit_BoolOp(self, node):
        self.generic_visit(node)
        if isinstance(node.op, ast.And):
            op = ast.BitAnd()
        elif isinstance(node.op, ast.Or):
            op = ast.BitOr()
        else:
            return node
            
        left = node.values[0]
        for right in node.values[1:]:
            left = ast.BinOp(left=left, op=op, right=right)
        return left

    def visit_UnaryOp(self, node):
        self.generic_visit(node)
        if isinstance(node.op, ast.Not):
            node.op = ast.Invert()
        return node

    def visit_Compare(self, node):
        self.generic_visit(node)
        if len(node.ops) <= 1:
            return node
            
        compares = []
        current_left = node.left
        for op, comp in zip(node.ops, node.comparators):
            compares.append(ast.Compare(left=current_left, ops=[op], comparators=[comp]))
            current_left = comp
            
        left = compares[0]
        for right in compares[1:]:
            left = ast.BinOp(left=left, op=ast.BitAnd(), right=right)
        return left

def _normalize_decimal_commas(rule: str) -> str:
    """
    Replaces European decimal commas (e.g. 1,5 -> 1.5) while preserving argument-separator commas
    inside whitelisted multi-argument function calls like min(10,20), max(1,2), round(x,2).
    """
    out = []
    i = 0
    n = len(rule)
    fn_paren_depths: list[int] = []
    depth = 0
    while i < n:
        ch = rule[i]
        if ch == "(":
            # Check if preceded by min/max/round identifier
            prefix = rule[:i].rstrip()
            m = re.search(r"\b(min|max|round)$", prefix, re.IGNORECASE)
            depth += 1
            if m:
                fn_paren_depths.append(depth)
            out.append(ch)
            i += 1
        elif ch == ")":
            if fn_paren_depths and fn_paren_depths[-1] == depth:
                fn_paren_depths.pop()
            depth = max(0, depth - 1)
            out.append(ch)
            i += 1
        elif (
            ch == ","
            and not fn_paren_depths
            and i > 0
            and i + 1 < n
            and rule[i - 1].isdigit()
            and rule[i + 1].isdigit()
        ):
            out.append(".")
            i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def parse_and_rewrite_rule(rule: str) -> tuple[str, str, dict]:
    """
    Parses a custom rule string (e.g. "(price - ema(21)) / atr(14) > 1.5")
    Returns a tuple:
      - polars_expr_str: for entry filtering in Polars (e.g. "(pl.col('underlying_last') - pl.col('ema_21')) / pl.col('atr_14') > 1.5")
      - python_expr_str: for exit evaluation in Python (e.g. "(underlying_last - ema_21) / atr_14 > 1.5")
      - indicators: dictionary of indicator types and periods found, e.g. {"sma": [50], "ema": [21], "atr": [14]}
    """
    # Replace decimal commas with periods (e.g. 1,5 -> 1.5) without breaking min(10,20)/max(1,2)/round(x,2)
    rule = _normalize_decimal_commas(rule)
    
    # Find all indicators with optional spaces
    indicators = {
        "sma_vix3m": [],
        "ema_vix3m": [],
        "sma_vix": [],
        "ema_vix": [],
        "sma": [],
        "ema": [],
        "atr": [],
    }
    
    for ind in ["sma_vix3m", "ema_vix3m", "sma_vix", "ema_vix", "sma", "ema", "atr"]:
        pattern = re.compile(rf"\b{ind}\s*\(\s*(\d+)\s*\)", re.IGNORECASE)
        for match in pattern.finditer(rule):
            period = int(match.group(1))
            if period <= 0:
                raise ValueError(f"Indicator '{ind}({period})' must have a positive period >= 1.")
            if period not in indicators[ind]:
                indicators[ind].append(period)
                
    # Normalize price/close aliases and VIX/VIX3M indicators (case-insensitive, whole words only)
    rule_clean = rule
    rule_clean = re.sub(r"\bprice\b", "underlying_last", rule_clean, flags=re.IGNORECASE)
    rule_clean = re.sub(r"\bclose\b", "underlying_last", rule_clean, flags=re.IGNORECASE)
    rule_clean = re.sub(r"\bvix\b", "vix", rule_clean, flags=re.IGNORECASE)
    rule_clean = re.sub(r"\bvix3m\b", "vix3m", rule_clean, flags=re.IGNORECASE)
    rule_clean = re.sub(r"\bvix_ratio\b", "vix_ratio", rule_clean, flags=re.IGNORECASE)
    rule_clean = re.sub(r"\biv_rank\b", "vix_rank", rule_clean, flags=re.IGNORECASE)
    rule_clean = re.sub(r"\bvix_rank\b", "vix_rank", rule_clean, flags=re.IGNORECASE)
    
    # Generate python expression string (e.g. replace ema(21) with ema_21)
    py_expr = rule_clean
    for ind, periods in indicators.items():
        for p in periods:
            pattern = re.compile(rf"\b{ind}\s*\(\s*{p}\s*\)", re.IGNORECASE)
            py_expr = pattern.sub(f"{ind}_{p}", py_expr)
            
    # Validate AST safety and transform for Polars
    tree = validate_rule_ast(py_expr, original_rule=rule)
    try:
        transformer = PolarsTransformer()
        transformed_tree = transformer.visit(tree)
        pl_expr_raw = ast.unparse(transformed_tree)
    except Exception:
        # Fallback to regex-based replacement if AST unparsing fails
        pl_expr_raw = py_expr
        pl_expr_raw = re.sub(r"\bnot\b", "~", pl_expr_raw, flags=re.IGNORECASE)
        
    pl_expr = pl_expr_raw
    cols_to_wrap = ["underlying_last", "vix", "vix3m", "vix_ratio", "vix_rank"]
    for ind, periods in indicators.items():
        for p in periods:
            cols_to_wrap.append(f"{ind}_{p}")
            
    for col in cols_to_wrap:
        # Wrap whole words only using word boundary
        pl_expr = re.sub(rf"\b{col}\b", f"pl.col('{col}')", pl_expr)
        
    return pl_expr, py_expr, indicators
