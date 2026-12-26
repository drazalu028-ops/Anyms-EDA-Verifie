# -*- coding: utf-8 -*-
"""
====================================================================================================
ANYMS MOBILE EDA VERIFIER PRO — ANDROID NATIVE-FEEL EDITION
محرك التحقق الصوري وتوليد أنماط الأعطال للهواتف الذكية (واجهة لمس + استيراد ملفات + مشاركة)
====================================================================================================
"""

import os
import time
import json
import threading
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Dict, List, Set, Tuple, Optional

from kivy.clock import Clock
from kivy.core.clipboard import Clipboard
from kivy.lang import Builder
from kivy.metrics import dp
from kivymd.app import MDApp
from kivymd.toast import toast

try:
    from plyer import filechooser, share
    HAS_PLYER = True
except Exception:
    HAS_PLYER = False

# ==================================================================================================
# 1. محلل المنطق الرسمي الصافي (Pure-Python DPLL/CDCL SAT Solver)
# ==================================================================================================

class PureSatSolver:
    def __init__(self):
        self.num_vars = 0
        self.clauses: List[List[int]] = []

    def new_var(self) -> int:
        self.num_vars += 1
        return self.num_vars

    def add_clause(self, lits: List[int]):
        s = set(lits)
        for lit in s:
            if -lit in s:
                return
        self.clauses.append(list(s))

    def encode_and(self, a: int, b: int, out: int):
        self.add_clause([-a, -b, out])
        self.add_clause([a, -out])
        self.add_clause([b, -out])

    def encode_or(self, a: int, b: int, out: int):
        self.add_clause([a, b, -out])
        self.add_clause([-a, out])
        self.add_clause([-b, out])

    def encode_not(self, a: int, out: int):
        self.add_clause([-a, -out])
        self.add_clause([a, out])

    def encode_xor(self, a: int, b: int, out: int):
        self.add_clause([-a, -b, -out])
        self.add_clause([a, b, -out])
        self.add_clause([a, -b, out])
        self.add_clause([-a, b, out])

    def solve(self, timeout_sec: float = 1.5) -> Optional[Dict[int, bool]]:
        start_time = time.perf_counter()
        n_vars = self.num_vars
        clauses = [list(c) for c in self.clauses]

        for c in clauses:
            if len(c) == 0:
                return None

        def unit_propagate(assign: Dict[int, bool]) -> Optional[Dict[int, bool]]:
            cur = dict(assign)
            changed = True
            while changed:
                if time.perf_counter() - start_time > timeout_sec:
                    return None
                changed = False
                for cl in clauses:
                    unassigned = []
                    satisfied = False
                    for lit in cl:
                        v = abs(lit)
                        if v in cur:
                            val = cur[v] if lit > 0 else not cur[v]
                            if val:
                                satisfied = True
                                break
                        else:
                            unassigned.append(lit)
                    if satisfied:
                        continue
                    if len(unassigned) == 0:
                        return None
                    if len(unassigned) == 1:
                        u_lit = unassigned[0]
                        cur[abs(u_lit)] = (u_lit > 0)
                        changed = True
            return cur

        def dpll(assign: Dict[int, bool]) -> Optional[Dict[int, bool]]:
            if time.perf_counter() - start_time > timeout_sec:
                return None
            prop = unit_propagate(assign)
            if prop is None:
                return None
            if len(prop) == n_vars:
                return prop

            best_var = None
            for v in range(1, n_vars + 1):
                if v not in prop:
                    best_var = v
                    break
            if best_var is None:
                return prop

            for val in (True, False):
                nxt = dict(prop)
                nxt[best_var] = val
                res = dpll(nxt)
                if res is not None:
                    return res
            return None

        return dpll({})

# ==================================================================================================
# 2. تمثيل الدائرة ومحلل صيغة ISCAS (.bench) القياسية
# ==================================================================================================

SUPPORTED_GATES = {"AND", "OR", "NOT", "NAND", "NOR", "XOR", "XNOR", "BUF", "DFF"}

@dataclass
class GateNode:
    name: str
    gate_type: str
    inputs: List[str]
    output: str

class UnifiedCircuit:
    def __init__(self, name: str):
        self.name = name
        self.primary_inputs: List[str] = []
        self.primary_outputs: List[str] = []
        self.gates: Dict[str, GateNode] = {}
        self.wires: Set[str] = set()
        self.dffs: List[GateNode] = []
        self.comb_order: List[GateNode] = []

    def add_pi(self, wire: str):
        if wire not in self.primary_inputs:
            self.primary_inputs.append(wire)
            self.wires.add(wire)

    def add_po(self, wire: str):
        if wire not in self.primary_outputs:
            self.primary_outputs.append(wire)
            self.wires.add(wire)

    def add_gate(self, name: str, gate_type: str, inputs: List[str], output: str):
        gtype = gate_type.upper()
        assert gtype in SUPPORTED_GATES, f"بوابة غير مدعومة: {gtype}"
        assert output not in self.gates, f"قصر دائرة (Short): السلك {output} مكرر!"
        node = GateNode(name=name, gate_type=gtype, inputs=list(inputs), output=output)
        self.gates[output] = node
        self.wires.add(output)
        for inp in inputs:
            self.wires.add(inp)
        if gtype == "DFF":
            self.dffs.append(node)

    def compile_and_validate(self):
        for w in self.wires:
            assert w in self.primary_inputs or w in self.gates, f"سلك غير متصل بمصدر: {w}"

        in_degree = {}
        adj = defaultdict(list)
        comb_nodes = [g for g in self.gates.values() if g.gate_type != "DFF"]
        for g in comb_nodes:
            deg = 0
            for inp in g.inputs:
                if inp in self.gates and self.gates[inp].gate_type != "DFF":
                    adj[inp].append(g.output)
                    deg += 1
            in_degree[g.output] = deg

        q = deque([out for out, deg in in_degree.items() if deg == 0])
        ordered = []
        while q:
            curr = q.popleft()
            ordered.append(self.gates[curr])
            for nxt in adj[curr]:
                in_degree[nxt] -= 1
                if in_degree[nxt] == 0:
                    q.append(nxt)

        assert len(ordered) == len(comb_nodes), "خطأ: حلقة توافقية مغلقة في الدائرة!"
        self.comb_order = ordered

    def get_cone_of_influence(self, targets: List[str]) -> Set[str]:
        visited = set(targets)
        queue = deque(targets)
        while queue:
            w = queue.popleft()
            if w in self.gates:
                for inp in self.gates[w].inputs:
                    if inp not in visited:
                        visited.add(inp)
                        queue.append(inp)
        return visited

    @staticmethod
    def from_bench_text(bench_code: str, name: str = "Anyms_DUT") -> "UnifiedCircuit":
        ckt = UnifiedCircuit(name)
        gate_idx = 0
        for raw_line in bench_code.splitlines():
            line = raw_line.split("#")[0].strip()
            if not line:
                continue
            upper = line.upper()
            if upper.startswith("INPUT(") and line.endswith(")"):
                ckt.add_pi(line[6:-1].strip())
            elif upper.startswith("OUTPUT(") and line.endswith(")"):
                ckt.add_po(line[7:-1].strip())
            elif "=" in line:
                lhs, rhs = line.split("=", 1)
                out_w = lhs.strip()
                rhs = rhs.strip()
                p_open = rhs.find("(")
                p_close = rhs.rfind(")")
                assert p_open != -1 and p_close != -1, f"صيغة غير صحيحة: {line}"
                gtype = rhs[:p_open].strip().upper()
                inps = [x.strip() for x in rhs[p_open + 1 : p_close].split(",") if x.strip()]
                gate_idx += 1
                ckt.add_gate(f"G{gate_idx}", gtype, inps, out_w)
        assert len(ckt.gates) > 0, "الدائرة فارغة ولا تحتوي على أي بوابات!"
        ckt.compile_and_validate()
        return ckt

# ==================================================================================================
# 3. المحاكي المنطقي الصريح (بوابة التحقق الذاتي Ground Truth)
# ==================================================================================================

def simulate_circuit(
    circuit: UnifiedCircuit,
    input_sequence: List[Dict[str, int]],
    fault: Optional[Tuple[str, int]] = None,
) -> List[Dict[str, int]]:
    dff_state = {dff.output: 0 for dff in circuit.dffs}
    trace = []

    def apply_f(w: str, val: int) -> int:
        if fault is not None and fault[0] == w:
            return int(fault[1])
        return int(val)

    for pi_vals in input_sequence:
        w_val: Dict[str, int] = {}
        for pi in circuit.primary_inputs:
            w_val[pi] = apply_f(pi, pi_vals.get(pi, 0) & 1)
        for dff in circuit.dffs:
            w_val[dff.output] = apply_f(dff.output, dff_state[dff.output])

        for g in circuit.comb_order:
            ivs = [w_val[i] for i in g.inputs]
            gt = g.gate_type
            if gt == "BUF":
                res = ivs[0]
            elif gt == "NOT":
                res = 1 - ivs[0]
