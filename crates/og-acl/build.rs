use std::collections::BTreeSet;
use std::path::{Path, PathBuf};

fn probe_archive(compiler: &cc::Tool, archive: &str) -> Option<PathBuf> {
    let out = compiler
        .to_command()
        .arg(format!("-print-file-name={archive}"))
        .output()
        .ok()?;
    if !out.status.success() {
        return None;
    }
    let raw = String::from_utf8_lossy(&out.stdout).trim().to_string();
    if raw.is_empty() || raw == archive {
        return None;
    }
    let path = Path::new(&raw);
    if !path.is_file() {
        return None;
    }
    path.canonicalize().ok().or_else(|| Some(path.to_path_buf()))
}

fn main() {
    println!("cargo:rerun-if-changed=csrc/oz_acl_bridge.cpp");
    println!("cargo:rerun-if-changed=vendor/acl/decompression/impl/decompression.hoyo.h");

    let target_os = std::env::var("CARGO_CFG_TARGET_OS").unwrap_or_default();
    let target_env = std::env::var("CARGO_CFG_TARGET_ENV").unwrap_or_default();

    let mut build = cc::Build::new();
    build
        .cpp(true)
        .std("c++17")
        .file("csrc/oz_acl_bridge.cpp")
        .include("vendor")
        .warnings(false);

    let compiler = build.get_compiler();
    if compiler.is_like_msvc() {
        build.flag("/EHsc");
    } else {
        build.flag("-fexceptions");
    }

    if target_os == "windows" && target_env == "gnu" {
        build.cpp_link_stdlib(None);
    }

    build.compile("og_acl");

    if target_os == "windows" && target_env == "gnu" {
        let mut search_dirs: BTreeSet<PathBuf> = BTreeSet::new();
        let mut has_stdcpp_a = false;
        let mut has_winpthread_a = false;
        for lib in ["libstdc++.a", "libwinpthread.a", "libgcc.a", "libgcc_eh.a"] {
            if let Some(found) = probe_archive(&compiler, lib) {
                if lib == "libstdc++.a" {
                    has_stdcpp_a = true;
                } else if lib == "libwinpthread.a" {
                    has_winpthread_a = true;
                }
                if let Some(parent) = found.parent() {
                    search_dirs.insert(parent.to_path_buf());
                }
            }
        }
        for dir in search_dirs {
            println!("cargo:rustc-link-search=native={}", dir.display());
        }
        if has_stdcpp_a {
            println!("cargo:rustc-link-lib=static=stdc++");
            if has_winpthread_a {
                println!("cargo:rustc-link-lib=static=winpthread");
            }
        } else {
            println!("cargo:rustc-link-lib=stdc++");
        }
    }
}
