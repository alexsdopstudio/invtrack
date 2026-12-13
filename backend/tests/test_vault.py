import io
import zipfile
from datetime import timedelta

from app.models import SwingBriefArchive
from app.swing import service
from app.vault import build_vault, vault_zip, write_vault

from .test_swing import END, cfg, seed_market, seed_stock


def _seed(db):
    seed_market(db, 0.001)
    seed_stock(db)
    c = cfg(min_net_support=2, max_holding_days=5)
    service.replay(db, END - timedelta(days=40), END, cfg=c)
    service.archive_brief(db, c)


def test_archive_one_brief_per_day(db):
    _seed(db)
    service.archive_brief(db, cfg())
    rows = db.query(SwingBriefArchive).all()
    assert len(rows) == 1 and rows[0].as_of == END
    assert rows[0].markdown.startswith("# Swing brief") and "regime" in rows[0].payload


def test_vault_notes_link_together(db):
    _seed(db)
    files = build_vault(db)
    assert f"Briefs/{END.isoformat()}.md" in files and "Tickers/AAA.md" in files
    idea_paths = [p for p in files if p.startswith("Ideas/")]
    assert idea_paths
    idea = files[idea_paths[0]]
    assert idea.startswith("---\ntype: swing-idea") and "[[AAA]]" in idea
    title = idea_paths[0][len("Ideas/"):-3]
    assert f"[[{title}]]" in files["Tickers/AAA.md"]


def test_vault_zip_and_write(db, tmp_path):
    _seed(db)
    zf = zipfile.ZipFile(io.BytesIO(vault_zip(db)))
    assert "InvTrack/README.md" in zf.namelist()
    n = write_vault(db, str(tmp_path / "vault"))
    assert n == len(zf.namelist()) and (tmp_path / "vault" / "Tickers" / "AAA.md").exists()
