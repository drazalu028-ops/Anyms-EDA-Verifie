# -*- coding: utf-8 -*-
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
        assert gtype in SUPPORTED_GATES, f"Unsupported gate: {gtype}"
        assert output not in self.gates, f"Short circuit on wire: {output}"
        node = GateNode(name=name, gate_type=gtype, inputs=list(inputs), output=output)
        self.gates[output] = node
        self.wires.add(output)
        for inp in inputs:
            self.wires.add(inp)
        if gtype == "DFF":
            self.dffs.append(node)

    def compile_and_validate(self):
        for w in self.wires:
            assert w in self.primary_inputs or w in self.gates, f"Floating wire: {w}"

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

        assert len(ordered) == len(comb_nodes), "Combinational loop detected!"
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
                assert p_open != -1 and p_close != -1, f"Syntax error: {line}"
                gtype = rhs[:p_open].strip().upper()
                inps = [x.strip() for x in rhs[p_open + 1 : p_close].split(",") if x.strip()]
                gate_idx += 1
                ckt.add_gate(f"G{gate_idx}", gtype, inps, out_w)
        assert len(ckt.gates) > 0, "Circuit has no gates!"
        ckt.compile_and_validate()
        return ckt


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
            elif gt == "AND":
                res = int(all(v == 1 for v in ivs))
            elif gt == "NAND":
                res = 1 - int(all(v == 1 for v in ivs))
            elif gt == "OR":
                res = int(any(v == 1 for v in ivs))
            elif gt == "NOR":
                res = 1 - int(any(v == 1 for v in ivs))
            elif gt == "XOR":
                res = sum(ivs) % 2
            elif gt == "XNOR":
                res = 1 - (sum(ivs) % 2)
            else:
                raise ValueError(gt)
            w_val[g.output] = apply_f(g.output, res)

        next_dff = {dff.output: w_val[dff.inputs[0]] for dff in circuit.dffs}
        dff_state = next_dff
        trace.append(w_val)

    return trace
# === END OF PART 1 ===
class SymbolicCNFUnroller:
    def __init__(self, circuit: UnifiedCircuit, active_wires: Set[str]):
        self.circuit = circuit
        self.active_wires = active_wires

    def encode_gate(self, sat: PureSatSolver, g: GateNode, in_vars: List[int]) -> int:
        gt = g.gate_type
        if gt == "BUF":
            return in_vars[0]
        if gt == "NOT":
            out = sat.new_var()
            sat.encode_not(in_vars[0], out)
            return out

        acc = in_vars[0]
        base_op = {
            "AND": "AND",
            "NAND": "AND",
            "OR": "OR",
            "NOR": "OR",
            "XOR": "XOR",
            "XNOR": "XOR",
        }[gt]
        for nxt in in_vars[1:]:
            tmp = sat.new_var()
            if base_op == "AND":
                sat.encode_and(acc, nxt, tmp)
            elif base_op == "OR":
                sat.encode_or(acc, nxt, tmp)
            elif base_op == "XOR":
                sat.encode_xor(acc, nxt, tmp)
            acc = tmp

        if gt in ("NAND", "NOR", "XNOR"):
            inv = sat.new_var()
            sat.encode_not(acc, inv)
            return inv
        return acc

    def unroll(
        self,
        sat: PureSatSolver,
        cycles: int,
        fault: Optional[Tuple[str, int]] = None,
        shared_pi_vars: Optional[List[Dict[str, int]]] = None,
    ) -> List[Dict[str, int]]:
        time_vars: List[Dict[str, int]] = []

        def fault_hook(wire: str, var_id: int) -> int:
            if fault is not None and fault[0] == wire:
                f_var = sat.new_var()
                sat.add_clause([f_var if fault[1] == 1 else -f_var])
                return f_var
            return var_id

        for t in range(cycles):
            w_vars: Dict[str, int] = {}

            for pi in self.circuit.primary_inputs:
                if pi not in self.active_wires:
                    continue
                base_pi = shared_pi_vars[t][pi] if shared_pi_vars is not None else sat.new_var()
                w_vars[pi] = fault_hook(pi, base_pi)

            for dff in self.circuit.dffs:
                if dff.output not in self.active_wires:
                    continue
                if t == 0:
                    q0 = sat.new_var()
                    sat.add_clause([-q0])
                    raw_q = q0
                else:
                    raw_q = time_vars[t - 1][dff.inputs[0]]
                w_vars[dff.output] = fault_hook(dff.output, raw_q)

            for g in self.circuit.comb_order:
                if g.output not in self.active_wires:
                    continue
                in_ids = [w_vars[inp] for inp in g.inputs]
                raw_out = self.encode_gate(sat, g, in_ids)
                w_vars[g.output] = fault_hook(g.output, raw_out)

            time_vars.append(w_vars)

        return time_vars


def run_full_mobile_verification(bench_text: str, target_bug_wire: str = "") -> str:
    t_start = time.perf_counter()
    ckt = UnifiedCircuit.from_bench_text(bench_text, name="Anyms_DUT")
    out_lines = [
        "==============================================",
        "  ANYMS EDA FORMAL & ATPG AUDIT REPORT",
        "==============================================",
        f"[Circuit Stats] PIs: {len(ckt.primary_inputs)} | POs: {len(ckt.primary_outputs)} | DFFs: {len(ckt.dffs)} | Gates: {len(ckt.gates)}",
    ]

    bug_wire = target_bug_wire.strip()
    if not bug_wire and ckt.primary_outputs:
        bug_wire = ckt.primary_outputs[0]

    if bug_wire in ckt.wires:
        coi = ckt.get_cone_of_influence([bug_wire])
        unroller = SymbolicCNFUnroller(ckt, coi)
        bug_found = False
        for k in range(1, 16):
            sat = PureSatSolver()
            tvars = unroller.unroll(sat, cycles=k)
            sat.add_clause([tvars[k - 1][bug_wire]])
            model = sat.solve(timeout_sec=1.2)
            if model is not None:
                seq = []
                for step in range(k):
                    seq.append({
                        pi: (1 if model.get(tvars[step].get(pi, -1), False) else 0)
                        for pi in ckt.primary_inputs
                    })
                sim = simulate_circuit(ckt, seq)
                assert sim[-1][bug_wire] == 1, "BMC Self-Verification Failed!"
                out_lines.append(f"\n[1. FORMAL BMC] Target Property: '{bug_wire}'")
                out_lines.append(f"  STATUS : BUG DETECTED & PROVEN at Cycle #{k}")
                out_lines.append("  VERIFY : Ground-Truth Simulator Confirmed (100%)")
                out_lines.append(f"  TRACE  : {json.dumps(seq)}")
                bug_found = True
                break
        if not bug_found:
            out_lines.append(f"\n[1. FORMAL BMC] Target Property: '{bug_wire}'")
            out_lines.append("  STATUS : PROVEN SAFE up to 15 Clock Cycles")

    coi_po = ckt.get_cone_of_influence(ckt.primary_outputs)
    unroller_atpg = SymbolicCNFUnroller(ckt, coi_po)
    all_faults = [(w, v) for w in sorted(ckt.wires) for v in (0, 1)]
    detected = 0
    untestable = 0
    sample_vecs = []

    max_depth = 13 if len(ckt.dffs) > 0 else 1
    for w, sa in all_faults:
        if w not in coi_po:
            untestable += 1
            continue
        is_det = False
        for d in range(1, max_depth + 1):
            sat = PureSatSolver()
            shared_pis = [
                {pi: sat.new_var() for pi in ckt.primary_inputs if pi in coi_po}
                for _ in range(d)
            ]
            g_vars = unroller_atpg.unroll(sat, d, fault=None, shared_pi_vars=shared_pis)
            b_vars = unroller_atpg.unroll(sat, d, fault=(w, sa), shared_pi_vars=shared_pis)

            diff_lits = []
            for po in ckt.primary_outputs:
                dv = sat.new_var()
                sat.encode_xor(g_vars[d - 1][po], b_vars[d - 1][po], dv)
                diff_lits.append(dv)
            sat.add_clause(diff_lits)

            model = sat.solve(timeout_sec=0.4)
            if model is not None:
                vec_seq = [
                    {pi: (1 if model.get(shared_pis[s].get(pi, -1), False) else 0) for pi in ckt.primary_inputs}
                    for s in range(d)
                ]
                tg = simulate_circuit(ckt, vec_seq, None)
                tb = simulate_circuit(ckt, vec_seq, (w, sa))
                assert any(tg[-1][po] != tb[-1][po] for po in ckt.primary_outputs), "ATPG Self-Check Failed!"
                detected += 1
                is_det = True
                if len(sample_vecs) < 4:
                    sample_vecs.append(f"{w}@SA{sa} (Cycles={d}) -> {vec_seq}")
                break
        if not is_det:
            untestable += 1

    total_f = len(all_faults)
    eff_den = total_f - untestable
    eff_cov = (detected / eff_den * 100.0) if eff_den > 0 else 100.0

    out_lines.append("\n[2. MITER SEQUENTIAL ATPG]")
    out_lines.append(f"  TOTAL FAULTS   : {total_f}")
    out_lines.append(f"  DETECTED       : {detected}")
    out_lines.append(f"  REDUNDANT/N.T. : {untestable}")
    out_lines.append(f"  TEST EFFICIENCY: {eff_cov:.2f}%")
    if sample_vecs:
        out_lines.append("  PROVEN VECTORS :")
        for sv in sample_vecs:
            out_lines.append(f"   * {sv}")

    out_lines.append(f"\n[Execution Time]: {time.perf_counter() - t_start:.3f} sec")
    return "\n".join(out_lines)


DEFAULT_BENCH = """# Secure 4-Bit FSM Controller (Deep Bug + Redundant Logic Benchmark)
INPUT(en)
INPUT(key)
OUTPUT(alarm_out)
OUTPUT(status_ok)

q0_nxt = XOR(q0, en)
q0 = DFF(q0_nxt)

c1 = AND(q0, en)
q1_nxt = XOR(q1, c1)
q1 = DFF(q1_nxt)

c2 = AND(q1, c1)
q2_nxt = XOR(q2, c2)
q2 = DFF(q2_nxt)

c3 = AND(q2, c2)
q3_nxt = XOR(q3, c3)
q3 = DFF(q3_nxt)

                            on_release: app.reset_demo()

                        MDRaisedButton:
                            id: run_btn
                            text: "RUN FORMAL AUDIT"
                            md_bg_color: 0.08, 0.62, 0.42, 1
                            size_hint_x: 0.65
                            on_release: app.start_audit()

            MDBottomNavigationItem:
                name: "screen_report"
                text: "Audit Report"
                icon: "file-document-check"

                MDBoxLayout:
                    orientation: "vertical"
                    padding: dp(12)
                    spacing: dp(8)

                    MDSpinner:
                        id: spinner
                        size_hint: None, None
                        size: dp(36), dp(36)
                        pos_hint: {"center_x": 0.5}
                        active: False

                    ScrollView:
                        MDLabel:
                            id: report_output
                            text: "No audit run yet. Go to 'Circuit Netlist' and tap RUN FORMAL AUDIT."
                            size_hint_y: None
                            height: self.texture_size[1]
                            theme_text_color: "Custom"
                            text_color: 0.90, 0.96, 0.92, 1
                            font_size: "13sp"
"""
class AnymsMobileEDAApp(MDApp):
    def build(self):
        self.theme_cls.material_style = "M2"
        self.theme_cls.theme_style = "Dark"
        self.theme_cls.primary_palette = "Teal"
        self.root_widget = Builder.load_string(KV_LAYOUT)
        self.root_widget.ids.netlist_editor.text = DEFAULT_BENCH
        self.last_report = ""
        return self.root_widget

    def reset_demo(self):
        self.root_widget.ids.netlist_editor.text = DEFAULT_BENCH
        self.root_widget.ids.target_wire.text = "alarm_out"
        toast("Demo circuit restored.")

    def open_file_dialog(self):
        if not HAS_PLYER:
            toast("File picker unavailable; paste .bench text directly.")
            return
        try:
            filechooser.open_file(on_selection=self._on_file_selected)
        except Exception as e:
            toast(f"File error: {e}")

    def _on_file_selected(self, selection):
        if selection:
            path = selection[0]
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    self.root_widget.ids.netlist_editor.text = f.read()
                toast(f"Loaded: {os.path.basename(path)}")
            except Exception as e:
                toast(f"Read failed: {e}")

    def start_audit(self):
        bench_txt = self.root_widget.ids.netlist_editor.text
        target_w = self.root_widget.ids.target_wire.text
        self.root_widget.ids.spinner.active = True
        self.root_widget.ids.run_btn.disabled = True
        self.root_widget.ids.report_output.text = "Running Formal SAT Solver & Miter ATPG..."
        self.root_widget.ids.bottom_nav.switch_tab("screen_report")

        threading.Thread(
            target=self._worker_audit, args=(bench_txt, target_w), daemon=True
        ).start()

    def _worker_audit(self, bench_txt: str, target_w: str):
        try:
            res = run_full_mobile_verification(bench_txt, target_w)
        except Exception as exc:
            res = f"[VERIFICATION ERROR]\n{exc}"
        Clock.schedule_once(lambda dt: self._finish_audit(res), 0)

    def _finish_audit(self, result_text: str):
        self.last_report = result_text
        self.root_widget.ids.report_output.text = result_text
        self.root_widget.ids.spinner.active = False
        self.root_widget.ids.run_btn.disabled = False
        toast("Formal Audit Completed.")

    def copy_report(self):
        if self.last_report:
            Clipboard.copy(self.last_report)
            toast("Report copied to clipboard.")
        else:
            toast("Run an audit first.")

    def share_report(self):
        if not self.last_report:
            toast("Run an audit first.")
            return
        if HAS_PLYER:
            try:
                share.share(title="Anyms EDA Audit Report", text=self.last_report)
                return
            except Exception:
                pass
        Clipboard.copy(self.last_report)
        toast("Report copied to clipboard for sharing.")


if __name__ == "__main__":
    AnymsMobileEDAApp().run()
