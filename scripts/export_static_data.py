#!/usr/bin/env python3
"""Export the SQLite ontology into a browser-friendly static graph snapshot."""

import argparse
import json
import shutil
import sqlite3
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def parse_json(value, fallback):
    if value is None:
        return fallback
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return fallback


def rows(conn, query, params=()):
    return [dict(row) for row in conn.execute(query, params).fetchall()]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", default=ROOT / "ontology.db", type=Path)
    parser.add_argument("--output", default=ROOT / "public/demo-data/graph-snapshot.json", type=Path)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as temp_dir:
        working_db = Path(temp_dir) / "ontology.db"
        shutil.copy2(args.database, working_db)
        conn = sqlite3.connect(working_db)
        conn.row_factory = sqlite3.Row

        object_count = conn.execute("SELECT COUNT(*) FROM ontology_objects WHERE COALESCE(is_deleted, 0) = 0").fetchone()[0]
        if object_count == 0:
            conn.executescript((ROOT / "db/demo_seed.sql").read_text(encoding="utf-8"))
            conn.commit()

        asset_types = rows(conn, "SELECT * FROM asset_types WHERE COALESCE(is_active, 1) = 1 ORDER BY display_order, id")
        relation_types = rows(conn, "SELECT * FROM relation_types WHERE COALESCE(is_active, 1) = 1 ORDER BY display_order, id")
        objects = rows(conn, "SELECT * FROM ontology_objects WHERE COALESCE(is_deleted, 0) = 0 ORDER BY id")
        relations = rows(conn, "SELECT * FROM ontology_relations WHERE COALESCE(is_deleted, 0) = 0 ORDER BY id")
        properties = rows(conn, "SELECT object_id, property_key, property_value FROM object_properties ORDER BY id")
        rules = rows(conn, "SELECT source_type_code, relation_type_code, target_type_code FROM relation_schema_rules WHERE COALESCE(is_allowed, 1) = 1")

        type_map = {item["code"]: item for item in asset_types}
        relation_type_map = {item["code"]: item for item in relation_types}
        object_map = {item["id"]: item for item in objects}
        schema_set = {(r["source_type_code"], r["relation_type_code"], r["target_type_code"]) for r in rules}
        property_map = {}
        for item in properties:
            property_map.setdefault(item["object_id"], []).append({"key": item["property_key"], "value": item["property_value"]})

        nodes = []
        for obj in objects:
            asset_type = type_map.get(obj["object_type_code"], {})
            nodes.append({
                "id": f"obj-{obj['id']}", "objectId": obj["id"], "label": obj["name"],
                "type": obj["object_type_code"], "typeName": asset_type.get("name", obj["object_type_code"]),
                "color": asset_type.get("color") or "#6366f1", "icon": asset_type.get("icon_name") or "Database",
                "status": obj["status"] or "draft", "tags": parse_json(obj["tags_json"], []),
                "ai_confidence": float(obj["ai_confidence"]) if obj["ai_confidence"] is not None else None,
                "short_description": obj["short_description"],
            })

        edges, relation_details = [], {}
        for rel in relations:
            source, target = object_map.get(rel["from_object_id"]), object_map.get(rel["to_object_id"])
            if not source or not target:
                continue
            rt = relation_type_map.get(rel["relation_type"], {})
            valid = not schema_set or (source["object_type_code"], rel["relation_type"], target["object_type_code"]) in schema_set
            edge = {
                "id": f"rel-{rel['id']}", "relationId": rel["id"], "source": f"obj-{source['id']}",
                "target": f"obj-{target['id']}", "relation_type": rel["relation_type"],
                "label": rt.get("name_zh", rel["relation_type"]), "reverse_label": rt.get("reverse_name_zh") or "",
                "color": rt.get("color") or "#6b7280", "line_style": rt.get("line_style") or "solid",
                "is_schema_valid": valid, "remark": rel["remark"],
                "weight": float(rel["weight"]) if rel["weight"] is not None else 1.0,
            }
            edges.append(edge)
            relation_details[str(rel["id"])] = {
                "id": rel["id"], "relation_type": rel["relation_type"], "name_zh": edge["label"],
                "reverse_name_zh": edge["reverse_label"], "color": edge["color"], "line_style": edge["line_style"],
                "remark": rel["remark"], "weight": edge["weight"], "status": rel["status"] or "active",
                "ai_confidence": float(rel["ai_confidence"]) if rel["ai_confidence"] is not None else None,
                "is_schema_valid": valid,
                "from_object": {"id": source["id"], "name": source["name"], "type_code": source["object_type_code"], "type_name": type_map.get(source["object_type_code"], {}).get("name", source["object_type_code"])},
                "to_object": {"id": target["id"], "name": target["name"], "type_code": target["object_type_code"], "type_name": type_map.get(target["object_type_code"], {}).get("name", target["object_type_code"])},
                "created_at": rel["created_at"], "created_by": rel["created_by"],
            }

        object_details = {}
        for obj in objects:
            asset_type = type_map.get(obj["object_type_code"], {})
            forward, reverse = [], []
            for edge in edges:
                rel = relation_details[str(edge["relationId"])]
                if edge["source"] == f"obj-{obj['id']}":
                    target = rel["to_object"]
                    forward.append({"relation_id": edge["relationId"], "relation_type": edge["relation_type"], "label": edge["label"], "target_id": target["id"], "target_name": target["name"], "target_type": target["type_code"], "target_type_name": target["type_name"], "is_schema_valid": edge["is_schema_valid"]})
                if edge["target"] == f"obj-{obj['id']}":
                    source = rel["from_object"]
                    reverse.append({"relation_id": edge["relationId"], "relation_type": edge["relation_type"], "label": edge["reverse_label"] or edge["label"], "source_id": source["id"], "source_name": source["name"], "source_type": source["type_code"], "source_type_name": source["type_name"], "is_schema_valid": edge["is_schema_valid"]})
            object_details[str(obj["id"])] = {
                "id": obj["id"], "object_type_code": obj["object_type_code"], "object_type_name": asset_type.get("name", obj["object_type_code"]),
                "object_type_color": asset_type.get("color") or "#6366f1", "name": obj["name"], "short_description": obj["short_description"],
                "full_description": obj["full_description"], "status": obj["status"] or "draft",
                "ai_confidence": float(obj["ai_confidence"]) if obj["ai_confidence"] is not None else None,
                "tags": parse_json(obj["tags_json"], []), "attachment_filename": obj["attachment_filename"],
                "attachment_path": obj["attachment_path"], "external_link": obj["external_link"], "kpi_formula": obj["kpi_formula"],
                "created_by": obj["created_by"], "created_at": obj["created_at"], "updated_at": obj["updated_at"],
                "properties": property_map.get(obj["id"], []), "forward_relations": forward, "reverse_relations": reverse,
            }

        type_counts = Counter(obj["object_type_code"] for obj in objects)
        status_counts = Counter(obj["status"] or "draft" for obj in objects)
        relation_counts = Counter(rel["relation_type"] for rel in relations)
        stats = {
            "type_stats": [{"code": code, "name": item["name"], "color": item.get("color") or "#6366f1", "count": type_counts[code]} for code, item in type_map.items() if type_counts[code]],
            "status_stats": [{"status": key, "count": value} for key, value in status_counts.items()],
            "relation_stats": [{"code": code, "name": item["name_zh"], "color": item.get("color") or "#6b7280", "count": relation_counts[code]} for code, item in relation_type_map.items() if relation_counts[code]],
            "total_nodes": len(nodes), "total_edges": len(edges),
        }
        exported_relation_types = [{key: item.get(key) for key in ("id", "code", "name_zh", "name_en", "reverse_name_zh", "description", "is_directed", "color", "line_style", "display_order")} for item in relation_types]
        asset_type_summaries = [{
            "id": item["id"], "code": item["code"], "name": item["name"], "description": item["description"],
            "icon_name": item["icon_name"], "color": item["color"], "display_order": item["display_order"],
            "record_count": type_counts[item["code"]],
            "sample_items": [obj["name"] for obj in objects if obj["object_type_code"] == item["code"]][:3],
        } for item in asset_types if type_counts[item["code"]]]
        snapshot = {"generated_from": args.database.name, "assetTypes": asset_type_summaries, "graph": {"nodes": nodes, "edges": edges, "meta": {"total_nodes": len(nodes), "total_edges": len(edges)}}, "stats": stats, "relationTypes": exported_relation_types, "objectDetails": object_details, "relationDetails": relation_details}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Exported {len(nodes)} nodes and {len(edges)} edges to {args.output}")


if __name__ == "__main__":
    main()
