#include "dynamics_shallow_water_source_2d_coriolis_model.cuh"

#include <cstddef>
#include <cuda_runtime.h>
#include <stdexcept>

namespace dynamics_shallow_water_source_2d_coriolis_model {
namespace {

void check(cudaError_t status) {
    if (status != cudaSuccess) {
        throw std::runtime_error(cudaGetErrorString(status));
    }
}

// One thread per interior cell; the component index is the fastest of U and S.
__global__ void coriolis_source(const dp* f, const dp* U, dp* S, int nx, int ny) {
    const int cell = blockIdx.x * blockDim.x + threadIdx.x;
    if (cell < nx * ny) {
        const int i = cell % nx;
        const int j = cell / nx;
        const dp local_f = f[i + nx * j];
        S[3 * cell] = 0.0;
        S[3 * cell + 1] = local_f * U[3 * cell + 2];
        S[3 * cell + 2] = -local_f * U[3 * cell + 1];
    }
}

}  // namespace

void dynamics_shallow_water_source_2d_coriolis__apply(
    int ncomp,
    int nx,
    int ny,
    spec2science::View<const dp, 2> f,
    spec2science::View<const dp, 3> U,
    spec2science::View<dp, 3> S,
    bool& guard_pass) {
    guard_pass = ncomp == 3 && nx >= 1 && ny >= 1;
    if (!guard_pass) {
        return;
    }
    for (int cell = 0; cell < nx * ny; ++cell) {
        guard_pass = guard_pass && U.data[3 * cell] > 0.0;
    }
    if (!guard_pass) {
        return;
    }

    const int cells = nx * ny;
    const std::size_t field_bytes = 3 * cells * sizeof(dp);
    dp* buffer = nullptr;
    check(cudaMalloc(&buffer, 2 * field_bytes + cells * sizeof(dp)));
    dp* source = buffer + 3 * cells;
    dp* parameter = source + 3 * cells;
    check(cudaMemcpy(buffer, U.data, field_bytes, cudaMemcpyHostToDevice));
    check(cudaMemcpy(parameter, f.data, cells * sizeof(dp), cudaMemcpyHostToDevice));

    const int block = spec2science::launch_block_size;
    const int grid = (cells + block - 1) / block;
    coriolis_source<<<grid, block>>>(parameter, buffer, source, nx, ny);
    check(cudaGetLastError());
    check(cudaMemcpy(S.data, source, field_bytes, cudaMemcpyDeviceToHost));
    check(cudaFree(buffer));
}

}  // namespace dynamics_shallow_water_source_2d_coriolis_model
