"""Run the simulation checks as one consistent transaction."""
import time
import studio_core as core
import studio_artifacts as artifacts
import studio_audit as audit

def verify(project=core.DEMO,rebuild=True):
    began=time.monotonic()
    with core.exclusive():
        if not core.is_sim_project(project):
            raise ValueError("Only the simulation teaching project or its registered copies can run this workflow.")
        res={"project":project,"ok":False,"simulation_only":True,"stage":"build"}
        result=core.build(project,"Debug",rebuild)
        res["build"]={k:result[k] for k in ("ok","summary","seconds","reasons","diagnostics","log","input_hash")}
        if "verification_rebuild" in result:res["build"]["verification_rebuild"]=result["verification_rebuild"]
        if not result["ok"]:
            res["next_step"]="Check studio_diagnostics, correct the source and rebuild."
            return res
        elf,meta=core.checked_demo(project)
        sha=meta["elf_hashes"][elf.name]
        res["elf_sha256"]=sha
        fw=artifacts.firmware(project,"Debug","analyze",3)
        res["usage"]={k:fw[k] for k in ("flash_bytes","ram_bytes","text_bytes","data_bytes","bss_bytes")}
        coverage=audit.audit(project,"Debug",10)
        res["build_audit"]={k:coverage.get(k) for k in ("clean","summary","warnings","log_verified","map_verified") if k in coverage}
        if not coverage.get("clean"): res["build_audit"]["details"]=coverage["files"][:5]
        res["tests"]={}
        for name in ("queue","led"):
            report=core.run_demo(name,project)
            current=report["firmware"]["sha256"]==sha and meta==core.checked_demo(project)[1]
            res["tests"][name]={"ok":report["ok"] and current,
                                "passed":sum(report["checks"].values()),"total":len(report["checks"]),
                                "failed_checks":[k for k,v in report["checks"].items() if not v],
                                "serial_log":report["serial_log"],"last_sample":report["last_sample"],
                                "raw_sha256":report["firmware"]["raw_sha256"]}
            if name=="led":res["tests"][name].update(monitor=report["monitor"],flips=report["auto_flips_observed"])
        tests=res["tests"]
        res["same_binary"]=tests["queue"]["raw_sha256"]==tests["led"]["raw_sha256"]
        res["passed"]=sum(r["passed"] for r in tests.values())
        res["total"]=sum(r["total"] for r in tests.values())
        res["ok"]=bool(res["same_binary"] and coverage.get("clean") and
                       all(t["ok"] for t in tests.values()) and core.demo_results(project)["all_passed"])
        res["stage"]="complete" if res["ok"] else "review"
        if not res["ok"]:res["next_step"]="See studio_audit and the failed_checks fields for the first mismatch."
        res["seconds"]=round(time.monotonic()-began,2)
        return res
