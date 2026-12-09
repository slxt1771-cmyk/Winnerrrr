import numpy as np
import pandas as pd

from research import dsr


def test_dsr_monotone_in_trials():
    r = np.random.default_rng(0).normal(0.001, 0.02, 2000)
    a = dsr.deflated_sharpe(r, 1)["dsr"]; b = dsr.deflated_sharpe(r, 50)["dsr"]
    assert 0 <= b < a <= 1


def test_pbo_noise_is_high():
    R = pd.DataFrame(np.random.default_rng(1).normal(0, 0.01, (1600, 10)))
    assert dsr.pbo_cscv(R, n_splits=8)["pbo"] > 0.2
