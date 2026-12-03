from gateway.config import BackendRef


class SmoothWeightedRoundRobin:
    def __init__(self,
                 candidates:list[BackendRef]
                 ):
        if not candidates:
            raise ValueError("At least one backend is required")
        self.candidates = list(candidates)

        self.total_weight = 0
        for candidate in candidates:
            self.total_weight += candidate.weight

        self.current_weight = [0] * len(candidates)

    def next_backend(self) -> BackendRef:
        for idx in range(len(self.candidates)):
            self.current_weight[idx] += self.candidates[idx].weight

        max_idx = max(range(len(self.candidates)), key=self.current_weight.__getitem__)

        self.current_weight[max_idx] -= self.total_weight

        return self.candidates[max_idx]
