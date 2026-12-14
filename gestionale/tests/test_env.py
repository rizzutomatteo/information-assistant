import os
import subprocess
import sys
from pathlib import Path


def test_configurazione_anagrafica_non_ruota_le_credenziali_esistenti(tmp_path):
    script = Path(__file__).resolve().parents[1] / "scripts/init_env.py"
    env = tmp_path / "gestionale.env"
    prima = "GESTIONALE_DATABASE=postgresql://gestionale_api:segreto@database:5432/gestionale_demo\nGESTIONALE_JWT_SECRET=immutato\n"
    env.write_text(prima)
    comando = [sys.executable, str(script), "--output", str(env), "--aggiungi-anagrafica"]
    r = subprocess.run(comando, check=True, capture_output=True, text=True)
    dopo = env.read_text()
    assert dopo.startswith(prima) and dopo.count("GESTIONALE_ANAGRAFICA_DATABASE=") == 1
    assert "gestionale_anagrafica:" in dopo and "segreto" not in r.stdout
    assert os.stat(env).st_mode & 0o777 == 0o600
    subprocess.run(comando, check=True, capture_output=True)
    assert env.read_text() == dopo
