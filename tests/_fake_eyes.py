"""Backends de olhos falsos para os testes (precisam ser importáveis por nome de módulo)."""
FULL = {"face_count": 0, "ear_min": None, "ear_main": None, "eye_sharpness": None, "faces_json": None}


class FakeA:
    closed = 0
    marker = "A"

    def analyze(self, rgb, gray=None):
        return dict(FULL, face_count=1)

    def close(self):
        FakeA.closed += 1


class FakeB:
    marker = "B"

    def analyze(self, rgb, gray=None):
        return dict(FULL, face_count=2)


class FakeIncomplete:
    def analyze(self, rgb, gray=None):
        return {"face_count": 3}             # contrato quebrado: faltam chaves


class FakeNotDict:
    def analyze(self, rgb, gray=None):
        return None
