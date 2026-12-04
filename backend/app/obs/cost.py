GPT4O_MINI_INPUT = 0.15 / 1_000_000
GPT4O_MINI_OUTPUT = 0.60 / 1_000_000


def estimate_cost(input_tokens: int, output_tokens: int) -> float:
    return round(input_tokens * GPT4O_MINI_INPUT + output_tokens * GPT4O_MINI_OUTPUT, 8)
