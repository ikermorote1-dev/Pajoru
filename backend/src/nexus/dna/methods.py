"""Method cards for System 01 — Market DNA."""

from __future__ import annotations

from nexus.core.epistemics import MethodCard, Status, register

SYSTEM = "market_dna"

VOLATILITY = register(
    MethodCard(
        id="dna.volatility_estimators",
        name="Range-based and close-to-close volatility estimators",
        system=SYSTEM,
        status=Status.CALCULATED,
        summary="Per-bar variance from close-to-close returns and from OHLC ranges (Parkinson, Garman–Klass, "
        "Rogers–Satchell, Yang–Zhang), annualised for a 24/7 market.",
        assumptions=(
            "Log prices follow a continuous diffusion within each bar.",
            "Annualisation uses 365 days × 24 hours (perpetual futures trade continuously).",
        ),
        limitations=(
            "Range estimators are biased downwards when the provider samples high/low discretely.",
            "Parkinson and Garman–Klass assume zero drift; Rogers–Satchell and Yang–Zhang do not.",
            "Jumps inflate every estimator; compare with the anomaly report.",
        ),
        references=(
            "Parkinson (1980)",
            "Garman & Klass (1980)",
            "Rogers & Satchell (1991)",
            "Yang & Zhang (2000)",
        ),
    )
)

EWMA = register(
    MethodCard(
        id="dna.ewma_volatility",
        name="EWMA volatility (RiskMetrics)",
        system=SYSTEM,
        status=Status.CALCULATED,
        summary="Exponentially weighted moving variance of log returns, λ configurable (default 0.94).",
        assumptions=("Zero-mean returns.",),
        limitations=("λ is a convention, not an estimate; reaction speed depends on it.",),
        references=("J.P. Morgan/Reuters (1996) RiskMetrics Technical Document",),
    )
)

GARCH = register(
    MethodCard(
        id="dna.garch11",
        name="GARCH(1,1) quasi-maximum likelihood",
        system=SYSTEM,
        status=Status.ESTIMATED,
        summary="σ²_t = ω + α ε²_{t−1} + β σ²_{t−1}, Gaussian QML with constant mean; persistence α+β, half-life "
        "ln(0.5)/ln(α+β), long-run variance ω/(1−α−β). Standard errors from the numerical Hessian.",
        assumptions=(
            "Symmetric response to positive and negative shocks.",
            "Parameters constant over the sample.",
        ),
        limitations=(
            "Parameters are estimated on the whole window; the conditional variance path is in-sample.",
            "Gaussian likelihood under fat tails gives consistent but inefficient estimates.",
            "Non-convergence is reported in model health rather than hidden.",
        ),
        references=("Bollerslev (1986)", "Engle (1982)"),
        causal=False,
    )
)

REGIMES = register(
    MethodCard(
        id="dna.hmm_regimes",
        name="Gaussian hidden Markov model regimes",
        system=SYSTEM,
        status=Status.ESTIMATED,
        summary="Baum–Welch EM with random restarts on log returns; states ordered by variance (calm → turbulent). "
        "Filtered probabilities are causal given the parameters; smoothed probabilities and the Viterbi "
        "path use the full sample.",
        assumptions=("Returns are conditionally Gaussian within a state.", "First-order Markov switching."),
        limitations=(
            "Parameters are fitted in-sample: regime labels near the end of the window can be revised "
            "when new data arrives.",
            "The number of states is chosen by the user; compare BIC across choices.",
            "Regimes are statistical states, not economic explanations.",
        ),
        references=("Hamilton (1989)", "Rabiner (1989)"),
        causal=False,
    )
)

ANOMALIES = register(
    MethodCard(
        id="dna.anomalies",
        name="Return shocks, volume spikes and variance breaks",
        system=SYSTEM,
        status=Status.CALCULATED,
        summary="Return shocks: r_t divided by the prior bar's EWMA volatility forecast (causal). Volume spikes: robust "
        "z-score of log volume against the trailing median/MAD (causal). Variance breaks: binary "
        "segmentation of a Gaussian variance-change likelihood with a BIC-type penalty (offline).",
        assumptions=("Thresholds are conventions (default 5σ shocks, 6 robust-σ volume spikes).",),
        limitations=(
            "A statistical anomaly is not an explanation; causes are only attributed through documented "
            "events in System 07.",
            "Variance breaks use the full sample and can move as data is added.",
            "Volume z-scores are not adjusted for intraday seasonality, which widens the trailing MAD of hourly "
            "log volume: on real hourly crypto data only extreme surges pass 6 robust σ (lower the threshold "
            "to see more).",
        ),
        references=("Killick et al. (2012) on change-point detection",),
    )
)

CORRELATION = register(
    MethodCard(
        id="dna.correlation",
        name="Correlation matrices with Fisher intervals and Ledoit–Wolf shrinkage",
        system=SYSTEM,
        status=Status.ESTIMATED,
        summary="Pearson or Spearman correlation of log returns on the common timestamps; Fisher-z 95 % intervals; "
        "Ledoit–Wolf shrinkage towards a scaled identity for a well-conditioned covariance.",
        assumptions=("Independent observations for the Fisher interval (returns are not i.i.d. in practice).",),
        limitations=(
            "Correlations are unstable across regimes; inspect rolling correlations.",
            "Volatility clustering makes Fisher intervals too narrow.",
        ),
        references=("Fisher (1921)", "Ledoit & Wolf (2004)"),
    )
)

LEAD_LAG = register(
    MethodCard(
        id="dna.lead_lag",
        name="Cross-correlation lead–lag scan",
        system=SYSTEM,
        status=Status.ESTIMATED,
        summary="corr(x_t, y_{t+k}) for k ∈ [−L, L]; the largest |ρ| is tested with a Bonferroni-adjusted Fisher "
        "interval over the 2L+1 lags scanned.",
        limitations=("A lead–lag correlation does not imply causation or exploitability after costs.",),
    )
)

SEASONALITY = register(
    MethodCard(
        id="dna.seasonality",
        name="Time-of-day and day-of-week profiles",
        system=SYSTEM,
        status=Status.ESTIMATED,
        summary="Mean |return|, realised volatility and relative volume by UTC hour and weekday, with standard errors "
        "and a Kruskal–Wallis test of equality across hours.",
        limitations=("Daylight-saving shifts of traditional markets move UTC patterns by one hour twice a year.",),
    )
)

FINGERPRINT = register(
    MethodCard(
        id="dna.fingerprint",
        name="Market behaviour fingerprint",
        system=SYSTEM,
        status=Status.CALCULATED,
        summary="Interpretable statistics of a window: volatility, skewness, kurtosis, Hill tail index, Hurst "
        "exponent, autocorrelation, volatility clustering, drawdown, trend strength, range ratio, volume trend.",
        limitations=("Higher moments and tail indices are noisy in short windows.",),
        references=("Hill (1975)", "Hurst (1951)"),
    )
)

ANALOGS = register(
    MethodCard(
        id="dna.analogs",
        name="Historical analog search",
        system=SYSTEM,
        status=Status.OBSERVED,
        summary="Ranks non-overlapping historical windows by robust-standardised fingerprint distance to the query "
        "window, and reports what was subsequently observed after each analog.",
        limitations=(
            "Analogs are a small sample of history, not a forecast. Subsequent outcomes are observed facts "
            "about past windows and carry no predictive guarantee.",
            "Analog windows end before the query window starts (no overlap).",
        ),
    )
)
