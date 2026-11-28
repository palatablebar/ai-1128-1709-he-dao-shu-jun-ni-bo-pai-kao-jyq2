from sklearn.linear_model import PoissonRegressor


def fit_dock_stay_estimate_estimator(features, berthing_receipt_outcomes):
    if features.ndim != 2 or len(features) != len(berthing_receipt_outcomes):
        raise ValueError('misaligned_training_rows')
    dock_stay_estimate_estimator = PoissonRegressor(alpha=.04, max_iter=300)
    dock_stay_estimate_estimator.fit(features, berthing_receipt_outcomes)
    return dock_stay_estimate_estimator
