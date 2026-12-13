"""採点。外部ライブラリ不要(sklearnは使わない)。0〜100点を返す。"""
from difflib import SequenceMatcher


def compute_score(true_answer, prediction, task_type="text"):
    if task_type == "text":
        return round(SequenceMatcher(None, str(true_answer), str(prediction)).ratio() * 100, 2)

    if task_type == "classification":
        if isinstance(true_answer, list) and isinstance(prediction, list):
            if not true_answer or len(true_answer) != len(prediction):
                return 0.0
            hit = sum(1 for a, b in zip(true_answer, prediction) if a == b)
            return round(hit / len(true_answer) * 100, 2)
        return 100.0 if true_answer == prediction else 0.0

    if task_type == "regression":
        try:
            mse = (float(true_answer) - float(prediction)) ** 2
        except (TypeError, ValueError):
            return 0.0
        return round(max(0.0, 100 - mse * 100), 2)

    return 0.0


if __name__ == "__main__":
    print("Text:", compute_score("猫は可愛い", "猫はかわいい"))
    print("Classification:", compute_score([1, 0, 1], [1, 1, 1], "classification"))
    print("Regression:", compute_score(42.0, 40.5, "regression"))
