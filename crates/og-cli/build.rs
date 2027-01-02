fn main() {
    #[cfg(target_os = "windows")]
    {
        let mut res = winres::WindowsResource::new();
        res.set("ProductName", "OpenGacha");
        res.set("FileDescription", "OpenGacha Native Multi-Game Rust Engine CLI");
        res.set("CompanyName", "OpenGacha Contributors");
        res.set("LegalCopyright", "Copyright (c) OpenGacha Contributors (Apache-2.0)");
        res.set("OriginalFilename", "opengacha-rs.exe");
        res.set("InternalName", "opengacha-rs");
        if let Err(err) = res.compile() {
            println!("cargo:warning=winres failed for og-cli: {err}");
        }
    }
}
