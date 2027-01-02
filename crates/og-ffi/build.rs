fn main() {
    #[cfg(target_os = "windows")]
    {
        let mut res = winres::WindowsResource::new();
        res.set("ProductName", "OpenGacha");
        res.set("FileDescription", "OpenGacha Native Acceleration Library (C-ABI FFI)");
        res.set("CompanyName", "OpenGacha Contributors");
        res.set("LegalCopyright", "Copyright (c) OpenGacha Contributors (Apache-2.0)");
        res.set("OriginalFilename", "opengacha_ffi.dll");
        res.set("InternalName", "opengacha_ffi");
        if let Err(err) = res.compile() {
            println!("cargo:warning=winres failed for og-ffi: {err}");
        }
    }
}
