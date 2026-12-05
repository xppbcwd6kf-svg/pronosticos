import json
from datetime import datetime
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import match_analysis as analysis
import update


def score(ts, home, away, hg, ag):
    return dict(ts=ts, home=home, away=away, hg=hg, ag=ag)


class MatchAnalysisTest(unittest.TestCase):
    def setUp(self):
        self.match = dict(
            home="Azules", away="Rojos", ts=10, p=[54, 26, 20], xg=[1.6, 0.8],
            counts_ok=False, src={"model": [55, 25, 20], "elo": [44, 28, 28]},
        )
        self.rows = [
            score(1, "Azules", "Uno", 2, 0), score(2, "Azules", "Dos", 1, 0),
            score(3, "Azules", "Tres", 0, 1), score(4, "Uno", "Rojos", 2, 0),
            score(5, "Dos", "Rojos", 1, 2), score(6, "Tres", "Rojos", 1, 1),
            score(7, "Uno", "Azules", 0, 5), score(8, "Rojos", "Dos", 5, 0),
            score(9, "Azules", "Rojos", 9, 9), score(10, "Azules", "Rojos", 9, 9),
        ]

    def test_prior_known_results_in_correct_venue(self):
        home, away = analysis.recent_split(self.rows, "Azules", "Rojos", 9)
        self.assertEqual(home, {"n": 3, "wins": 2, "gf": 1, "ga": 1/3})
        self.assertEqual(away, {"n": 3, "wins": 1, "gf": 1, "ga": 4/3})
        sections = dict(analysis.describe(self.match, self.rows, as_of=8))
        self.assertIn("2 de sus últimos 3", sections["Azules en casa"])
        self.assertIn("55 % y Elo 44 %", sections["Señales distintas"])
        self.assertIn("no respalda", sections["Datos insuficientes"])

    def test_handles_empty_history(self):
        sections = dict(analysis.describe(self.match))
        self.assertIn("No hay suficientes", sections["Azules en casa"])
        self.assertIn("No hay suficientes", sections["Rojos fuera"])

    def test_ai_input_only_needs_goals_and_is_labeled(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ia.json"
            path.write_text(json.dumps({"partidos": [
                dict(home="Azules", away="Rojos", fecha="2026-12-05", xg=[1.2, 0.9]),
                dict(home="Verdes", away="Grises", fecha="2026-12-05", xg=[-1, 0.9]),
            ]}))
            with patch.object(update, "IA_FILES", [path]), patch.object(update.model, "now_ts", return_value=0):
                predictions, _ = update.ia_matches()
        self.assertEqual(len(predictions), 1)
        p = predictions[0]
        self.assertFalse(p["counts_ok"])
        self.assertNotIn("corners", p)
        self.assertIn("estimaciones de IA", dict(p["analysis"])["Base del análisis"])
        self.assertNotIn(p["pick"]["key"], {"c85", "c95", "uc105", "k35", "k45", "uk55"})

    def test_ai_corners_are_shown_but_never_picked(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ia.json"
            path.write_text(json.dumps({"partidos": [
                dict(liga="Champions League", home="Azules", away="Rojos", fecha="2026-12-05", xg=[1.4, 1.1],
                     corners=[6, 5], cards=[2, 2], nota="Fase liga, jornada 6."),
            ]}))
            with patch.object(update, "IA_FILES", [path]), patch.object(update.model, "now_ts", return_value=0):
                predictions, _ = update.ia_matches()
        p = predictions[0]
        self.assertTrue(p["counts_ia"])
        self.assertFalse(p["counts_ok"])
        sections = dict(p["analysis"])
        self.assertEqual(sections["Contexto"], "Fase liga, jornada 6.")
        self.assertIn("orientativo", sections["Córners y tarjetas (estimación IA)"])
        self.assertNotIn(p["pick"]["key"], {"c85", "c95", "uc105", "k35", "k45", "uk55"})

    def test_market_disagreement_is_reported(self):
        m = dict(self.match, src={"model": [60, 22, 18], "market": [45, 28, 27]})
        sections = dict(analysis.describe(m))
        self.assertIn("60 % contra 45 %", sections["Modelo contra casas de apuestas"])

    def test_leagues_without_stats_get_estimated_corners_and_cards(self):
        p = dict(self.match, derby=False, over15=80, over25=55, over35=30, btts=45)
        update.estimate_counts(p, dict(ch=5.2, ca=4.3, kh=2.0, ka=2.3))
        self.assertTrue(p["counts_est"])
        self.assertGreater(p["corners"]["home"], p["corners"]["away"])
        self.assertIn("orientación", dict(analysis.describe(p))["Córners y tarjetas (estimación)"])
        self.assertNotIn(update.best_pick(p)["key"], {"c85", "c95", "uc105", "k35", "k45", "uk55"})

    def test_ai_previews_attach_to_data_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "notas.json"
            path.write_text(json.dumps({"notas": [dict(home="Azules", away="Rojos", fecha="1970-01-01", nota="Baja del 9 titular.")]}))
            p = dict(self.match, ts=3600 * 12, analysis=[("Lectura", "x")])
            with patch.object(update, "NOTAS", path):
                self.assertEqual(update.attach_notes([p]), 1)
        self.assertEqual(p["analysis"][0], ("Previa IA", "Baja del 9 titular."))

    def test_blend_without_odds_uses_model(self):
        with patch.object(update, "WEIGHTS", {"model": 0.0, "market": 0.8, "elo": 0.2}):
            self.assertEqual(update.blend({"model": [0.5, 0.3, 0.2], "market": None, "elo": None}), [50.0, 30.0, 20.0])

    def test_ai_results_grade_history_quickly(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = Path(tmp) / "resultados.json"
            hist = Path(tmp) / "history.json"
            ts = datetime(2026, 12, 4, 23, 0, tzinfo=update.TZ).timestamp()
            res.write_text(json.dumps({"resultados": [dict(home="Chiba", away="Kashima", fecha="2026-12-04", hg=0, ag=2)]}))
            hist.write_text(json.dumps({"E0|2026-12-04|Chiba|Kashima": dict(liga="J1", home="Chiba", away="Kashima", ts=ts,
                p=[30, 28, 42], over25=45, btts=48, pick=dict(key="win_a", label="Gana Kashima", p=42),
                safe=dict(key="dc_a", label="Kashima o empate", p=70))}))
            with patch.object(update, "RESULTADOS", res), patch.object(update, "HIST", hist), \
                 patch.object(update.model, "now_ts", return_value=ts + 86400):
                track = update.update_history([], {})
        self.assertEqual(track["total"], 1)
        self.assertTrue(track["recent"][0]["hit"])
        self.assertTrue(track["recent"][0]["hit_safe"])

    def test_three_markets_are_graded(self):
        h = dict(over25=40, xg=[1.1, 0.9],
                 corners=update.line_pick(dict(total=10.4, o85=72, o95=58, o105=45), "corners"),
                 cards=update.line_pick(dict(total=3.6, o35=52, o45=30, o55=15), "cards"),
                 result=dict(hg=1, ag=0, corners=8, cards=5, hit_o25=True))
        h["result"].update(hit_corners=update.line_hit(h["corners"], 8), hit_cards=update.line_hit(h["cards"], 5))
        t = update.three(h)
        self.assertEqual(t["goles"]["label"], "Menos de 2.5 goles")
        self.assertTrue(t["goles"]["hit"])
        self.assertEqual(t["corners"]["label"], "Más de 8.5 córners")
        self.assertFalse(t["corners"]["hit"])
        self.assertEqual(t["cards"]["label"], "Menos de 5.5 tarjetas")
        self.assertTrue(t["cards"]["hit"])

    def test_generate_html_without_live_fixtures(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "scripts").mkdir()
            template = update.ROOT / "scripts" / "template.html"
            (root / "scripts" / "template.html").write_text(template.read_text())
            with patch.object(update, "ROOT", root):
                update.render([], {}, {})
                self.assertIn("const D=[]", (root / "index.html").read_text())
                p = dict(self.match, analysis=[("Prueba", "<dato>")])
                update.render([p], {}, {})
                html = (root / "index.html").read_text()
                self.assertIn("const D=[", html)
                self.assertIn(r"\u003cdato>", html)
                self.assertNotIn("<dato>", html)


if __name__ == "__main__":
    unittest.main()
