# Sandbox Isolation Technology Evaluation

## 1. Objective

Evaluate stronger isolation technologies for the Job Portal code execution sandbox.

## 2. Technologies Evaluated

### gVisor
- Provides an application-kernel isolation layer.
- Uses the `runsc` OCI runtime.
- Supports Docker and Kubernetes.
- Supports ARM64 and x86_64 Linux.
- Requires a compatible Linux environment.

### Firecracker
- Uses lightweight micro virtual machines.
- Provides a separate guest-kernel boundary.
- Supports AArch64 and x86_64 Linux.
- Requires KVM and access to `/dev/kvm`.

## 3. Environment Assessment

Development environment: macOS Apple Silicon (ARM64), using Docker Desktop.

Observed results:
- Docker runtime: runc.
- gVisor runtime: not registered.
- KVM device: unavailable.

## 4. Evaluation Result

A live gVisor or Firecracker execution test could not be performed in the current Docker Desktop environment.

gVisor is recommended for the next Linux ARM64 compatibility test because it integrates directly with Docker.

Firecracker is a future option for deployments requiring microVM isolation and KVM-capable Linux infrastructure.

## 5. Conclusion

The Job Portal sandbox currently implements Docker network isolation, non-root execution, read-only filesystem, dropped Linux capabilities, privilege-escalation prevention, CPU and memory limits, process limits, and execution timeout.

gVisor and Firecracker remain candidates for stronger isolation and require testing on compatible Linux infrastructure before production adoption.