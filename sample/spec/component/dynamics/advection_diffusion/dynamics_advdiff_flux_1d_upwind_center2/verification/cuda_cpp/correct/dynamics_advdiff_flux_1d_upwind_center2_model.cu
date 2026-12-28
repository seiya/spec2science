#include "dynamics_advdiff_flux_1d_upwind_center2_model.cuh"

#include <cstddef>
#include <cuda_runtime.h>
#include <stdexcept>

namespace dynamics_advdiff_flux_1d_upwind_center2_model {
namespace {

void check(cudaError_t status) {
    if (status != cudaSuccess) {
        throw std::runtime_error(cudaGetErrorString(status));
    }
}

// One thread per face. The left cell of face k (0-based) is u_(k-1), stored at k - 1 + ng.
__global__ void face_fluxes(const dp* u, dp* adv, dp* dif, int faces, int ng, int upwind_offset,
                            dp a, dp nu, dp dx) {
    const int face = blockIdx.x * blockDim.x + threadIdx.x;
    if (face < faces) {
        const int left = face - 1 + ng;
        adv[face] = a * u[left + upwind_offset];
        dif[face] = -nu * ((u[left + 1] - u[left]) / dx);
    }
}

}  // namespace

void dynamics_advdiff_flux_1d_upwind_center2__compute_flux(
    int nx,
    int ng,
    spec2science::View<const dp, 1> u,
    dp a,
    dp nu,
    dp dx,
    dp dt,
    spec2science::View<dp, 1> flux_adv,
    spec2science::View<dp, 1> flux_dif,
    bool& guard_pass) {
    guard_pass = !(a == 0.0 || dx <= 0.0 || dt <= 0.0 || nx < 2 || ng < 1);
    if (!guard_pass) {
        return;
    }

    const int upwind_offset = a < 0.0 ? 1 : 0;
    const int faces = nx + 1;
    const std::size_t cells = static_cast<std::size_t>(nx) + 2 * static_cast<std::size_t>(ng);
    const std::size_t face_bytes = faces * sizeof(dp);
    dp* buffer = nullptr;
    check(cudaMalloc(&buffer, cells * sizeof(dp) + 2 * face_bytes));
    dp* adv = buffer + cells;
    dp* dif = adv + faces;
    check(cudaMemcpy(buffer, u.data, cells * sizeof(dp), cudaMemcpyHostToDevice));

    const int block = spec2science::launch_block_size;
    const int grid = (faces + block - 1) / block;
    face_fluxes<<<grid, block>>>(buffer, adv, dif, faces, ng, upwind_offset, a, nu, dx);
    check(cudaGetLastError());
    check(cudaMemcpy(flux_adv.data, adv, face_bytes, cudaMemcpyDeviceToHost));
    check(cudaMemcpy(flux_dif.data, dif, face_bytes, cudaMemcpyDeviceToHost));
    check(cudaFree(buffer));
}

}  // namespace dynamics_advdiff_flux_1d_upwind_center2_model
