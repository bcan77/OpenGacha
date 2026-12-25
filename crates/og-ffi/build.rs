fn main() {
    let target_os = std::env::var("CARGO_CFG_TARGET_OS").unwrap_or_default();
    let target_env = std::env::var("CARGO_CFG_TARGET_ENV").unwrap_or_default();
    if target_os == "windows" && target_env == "gnu" {
        // og-acl already probes and static-links libstdc++.a & libwinpthread.a;
        // ensure libgcc is also linked statically for a zero-MinGW-DLL cdylib.
        println!("cargo:rustc-cdylib-link-arg=-static-libgcc");
    }
}
