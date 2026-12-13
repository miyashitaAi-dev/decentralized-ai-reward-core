from difflib import SequenceMatcher
from sklearn.metrics import accuracy_score, mean_squared_error

def compute_score(true_answer, prediction, task_type="text"):
    if task_type == "text":
        ratio = SequenceMatcher(None, str(true_answer), str(prediction)).ratio()
        return round(ratio * 100, 2)

    elif task_type == "classification":
        if isinstance(true_answer, list) and isinstance(prediction, list):
            return round(accuracy_score(true_answer, prediction) * 100, 2)
        else:
            return int(true_answer == prediction) * 100

    elif task_type == "regression":
        try:
            mse = mean_squared_error([true_answer], [prediction])
            score = max(0, 100 - mse * 100)
            return round(score, 2)
        except:
            return 0

    return 0

if __name__ == "__main__":
    print("Text example:", compute_score("猫は可愛い", "猫はかわいい"))
    print("Classification example:", compute_score([1, 0, 1], [1, 1, 1], task_type="classification"))
    print("Regression example:", compute_score(42.0, 40.5, task_type="regression"))
