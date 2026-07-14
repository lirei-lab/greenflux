import unittest


class OptionalPlanningGateTest(unittest.TestCase):
    def test_require_cvxpy_message_when_absent(self):
        from greenflux.analysis._optional import require_cvxpy

        try:
            import cvxpy  # noqa: F401
        except ImportError:
            with self.assertRaises(ImportError) as ctx:
                require_cvxpy()
            self.assertIn("greenflux[planning]", str(ctx.exception))
        else:
            module = require_cvxpy()
            self.assertTrue(hasattr(module, "Problem"))


if __name__ == "__main__":
    unittest.main()
