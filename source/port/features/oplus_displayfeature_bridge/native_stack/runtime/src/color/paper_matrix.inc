// Generated from Xiaomi df_default.xml paperCoeff0..2; row-major math.
// SF1015 uses column-major mat4, so transport must transpose these coefficients.
constexpr double kPaperMatrices[3][9] = {
    {1, 0, 0, 0, 1, 0, 0, 0, 1},
    {0.686, 0.262, 0.052, 0.146, 0.816, 0.038, 0.08, 0.268, 0.652},
    {0.218, 0.693, 0.089, 0.218, 0.693, 0.089, 0.218, 0.693, 0.089},
};

void compose_paper_color_matrix(const PccDiagonal& diagonal, int paper_type, float matrix[16]) {
    const double gains[3] = {diagonal.red, diagonal.green, diagonal.blue};
    for (int i = 0; i < 16; ++i) matrix[i] = 0.0f;
    matrix[15] = 1.0f;
    for (int r = 0; r < 3; ++r) {
        for (int c = 0; c < 3; ++c) {
            matrix[c * 4 + r] = static_cast<float>(gains[r] * kPaperMatrices[paper_type][r * 3 + c]);
        }
    }
}
