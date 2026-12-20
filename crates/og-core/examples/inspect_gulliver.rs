use og_core::unity::*;
use std::collections::HashMap;
use std::path::PathBuf;

fn main() {
    let list = std::fs::read_to_string("/tmp/opencode/list.txt").unwrap();
    let blks: Vec<PathBuf> = list.lines().map(|l| PathBuf::from(l.trim())).filter(|p| p.is_file()).collect();
    let ws = UnityWorkspace::load_blk_paths(&blks).unwrap();
    println!("loaded {} cabs", ws.files.len());

    // Inspect prefab cab unique by name + blk 1924276850
    for cab in &ws.files {
        if cab.name_lower.contains("cab-d56e3f1ba5911bef7ea54dc800549044") && cab.blk_name == "1924276850.blk" {
            let obj_by_pid: HashMap<i64, &UnityObjectInfo> = cab.sf.objects.iter().map(|o| (o.path_id, o)).collect();
            for obj in &cab.sf.objects {
                if obj.class_id == 137 {
                    let smr = UnitySkinnedMeshRenderer::parse(&cab.sf, &cab.raw, obj).unwrap();
                    let go_pid = smr.base.game_object.path_id;
                    if let Some(go_obj) = obj_by_pid.get(&go_pid) {
                        let go = UnityGameObject::parse(&cab.sf, &cab.raw, go_obj).unwrap();
                        println!("SMR {} GO '{}' mesh=({},{}) mats={}", obj.path_id, go.name, smr.mesh.file_id, smr.mesh.path_id, smr.base.materials.len());
                        for cp in &go.components {
                            if let Some(co) = obj_by_pid.get(&cp.path_id) {
                                if co.class_id == 114 {
                                    let mut r = cab.sf.object_reader(&cab.raw, co).unwrap();
                                    let go_p = r.read_pptr(cab.sf.version).unwrap();
                                    let en = r.read_bool().unwrap(); r.align4();
                                    let script = r.read_pptr(cab.sf.version).unwrap();
                                    let mname = r.read_aligned_string().unwrap_or_default();
                                    println!("  MB go=({},{}) en={} script=({},{}) name={:?} remaining={} pos={}", go_p.file_id, go_p.path_id, en, script.file_id, script.path_id, mname, r.remaining(), r.pos);
                                    let slice = cab.sf.object_slice(&cab.raw, co).unwrap();
                                    let tail = &slice[r.pos..];
                                    println!("  tail[{}]: {:?}", tail.len(), tail);
                                    // dump strings >4 chars in tail
                                    let mut cur = Vec::new();
                                    for &b in tail {
                                        if (0x20..0x7f).contains(&b) { cur.push(b); } else {
                                            if cur.len() >= 4 { println!("    str: {}", String::from_utf8_lossy(&cur)); }
                                            cur.clear();
                                        }
                                    }
                                    if cur.len() >= 4 { println!("    str: {}", String::from_utf8_lossy(&cur)); }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
