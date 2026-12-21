import unittest

import numpy as np

from app.ga_engine import (
    EquationParseError,
    GAConfig,
    format_solution,
    parse_equation,
    solve,
)
from app.ga_engine.operators import evaluate_population


class EquationParserTests(unittest.TestCase):
    def test_normalizes_equation_and_evaluates_vectorized_population(self) -> None:
        parsed = parse_equation(" y + x^2 = sin(z) ")
        population = np.array([[2.0, 1.0, 0.0], [1.0, 2.0, 1.0]])

        self.assertEqual(parsed.variables, ("x", "y", "z"))
        np.testing.assert_allclose(parsed.evaluate(population), [5.0, 3.0 - np.sin(1.0)])

    def test_rejects_unsupported_python_syntax_and_unknown_functions(self) -> None:
        for equation in (
            "x.__class__ = 1",
            "__import__('os')",
            "unknown(x) = 0",
            "sin(x, y) = 0",
        ):
            with self.subTest(equation=equation):
                with self.assertRaises(EquationParseError):
                    parse_equation(equation)

    def test_rejects_invalid_equations(self) -> None:
        for equation in ("", "1 + 2 = 3", "x = 1 = 2", "x + = 2"):
            with self.subTest(equation=equation):
                with self.assertRaises(EquationParseError):
                    parse_equation(equation)

    def test_non_finite_function_results_become_infinite_errors(self) -> None:
        parsed = parse_equation("sqrt(x)")
        residuals = parsed.evaluate(np.array([[-1.0], [4.0]]))

        self.assertTrue(np.isinf(residuals[0]))
        self.assertEqual(residuals[1], 2.0)

    def test_parses_normalized_abs_equation(self) -> None:
        parsed = parse_equation("abs(2*x - 6) = 4")
        reparsed = parse_equation(parsed.normalized_equation)

        np.testing.assert_allclose(reparsed.evaluate(np.array([[1.0], [5.0]])), [0.0, 0.0])

    def test_operator_precedence_associativity_and_unary_power(self) -> None:
        # -x^2 = -(x^2), (-x)^2 = x^2, 2^3^2 = 2^(3^2) = 512, 2^-3 = 0.125
        eq_neg_sq = parse_equation("-x^2 + (-y)**2 + 2^3^2 * 0 + 2^-3")
        residuals = eq_neg_sq.evaluate(np.array([[3.0, -3.0]]))
        np.testing.assert_allclose(residuals, [-9.0 + 9.0 + 0.125])

        reparsed = parse_equation(eq_neg_sq.normalized_equation)
        np.testing.assert_allclose(reparsed.evaluate(np.array([[3.0, -3.0]])), residuals)

    def test_supports_constants_scientific_notation_and_all_math_functions(self) -> None:
        eq = parse_equation(
            "sin(pi/2) + ln(E) + log(100, 10) + ceil(1.2) + floor(1.8) + .5 + 1e-3*x = 7.5"
        )
        np.testing.assert_allclose(eq.evaluate(np.array([[1000.0]])), [1.0])

        reparsed = parse_equation(eq.normalized_equation)
        np.testing.assert_allclose(reparsed.evaluate(np.array([[1000.0]])), [1.0])

    def test_rejects_malformed_numbers_brackets_and_excessive_complexity(self) -> None:
        invalid_cases = (
            "   ",
            "x = ",
            " = x",
            "1.2.3 + x = 0",
            "1e + x = 0",
            "1e+ * x = 0",
            "2x = 4",
            "(x + 1 = 0",
            "x + 1) = 0",
            "() + x = 0",
            "sin() + x = 0",
            "sin(x,) = 0",
            "x // 2 = 1",
            "True + x = 1",
            "1e500 * x = 1",
            "(" * 80 + "x" + ")" * 80,
            " + ".join(["x"] * 100),
        )
        for equation in invalid_cases:
            with self.subTest(equation=equation):
                with self.assertRaises(EquationParseError):
                    parse_equation(equation)



class GASolverTests(unittest.TestCase):
    def test_format_solution_prefers_integer_when_it_meets_tolerance(self) -> None:
        formatted, error = format_solution(
            parse_equation("x^2 - 4 = 0"), {"x": 2.0001}, tolerance=1e-8
        )

        self.assertEqual(formatted, {"x": 2})
        self.assertEqual(error, 0.0)

    def test_format_solution_uses_three_decimals_when_integer_error_is_high(self) -> None:
        formatted, error = format_solution(
            parse_equation("x = 0"), {"x": 1.23456}, tolerance=1e-8
        )

        self.assertEqual(formatted, {"x": 1.235})
        self.assertEqual(error, 1.235)

    def test_solves_a_simple_equation_and_returns_generation_history(self) -> None:
        result = solve(
            "x = 0",
            GAConfig(
                bounds=(-1.0, 1.0),
                pop_size=100,
                max_generations=100,
                mutation_rate=0.2,
                tolerance=1e-3,
                random_seed=42,
            ),
        )

        self.assertEqual(result.status, "converged")
        self.assertLessEqual(result.final_error, 1e-3)
        self.assertEqual(result.generations_run, len(result.history))
        self.assertEqual(result.best_fitness, 1.0 / (1.0 + result.final_error))
        self.assertEqual(result.to_dict()["history"][0]["generation"], 1)

    def test_non_converged_result_stops_at_generation_limit(self) -> None:
        result = solve(
            "x = 0",
            GAConfig(
                bounds=(1.0, 2.0),
                pop_size=10,
                max_generations=3,
                mutation_rate=0.0,
                tolerance=1e-12,
                random_seed=7,
            ),
        )

        self.assertEqual(result.status, "max_generations_reached")
        self.assertEqual(result.generations_run, 3)
        self.assertGreaterEqual(result.final_error, 1.0)

    def test_config_rejects_invalid_bounds(self) -> None:
        with self.assertRaises(ValueError):
            GAConfig(bounds=(1.0, 1.0))

    def test_config_rejects_non_integer_population_size(self) -> None:
        with self.assertRaises(ValueError):
            GAConfig(pop_size=10.5)

    def test_invalid_domain_individuals_receive_zero_fitness(self) -> None:
        parsed = parse_equation("sqrt(x)")
        errors, fitness = evaluate_population(
            parsed, np.array([[-1.0], [4.0]])
        )

        self.assertTrue(np.isinf(errors[0]))
        self.assertEqual(fitness[0], 0.0)
        self.assertGreater(fitness[1], 0.0)


if __name__ == "__main__":
    unittest.main()
