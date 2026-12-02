#include <algorithm>
#include <array>
#include <cerrno>
#include <cstdint>
#include <cstring>
#include <fcntl.h>
#include <fstream>
#include <iostream>
#include <map>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <tuple>
#include <unistd.h>
#include <vector>

using U64 = uint64_t;
struct Region { U64 start, end, offset; std::string permissions, path; };
struct Type { std::string name, space; U64 nameOffset; };
struct Record {
    U64 ticks, shop, character;
    int32_t count, sequence;
    auto key() const { return std::make_tuple(ticks, shop, count, sequence, character); }
    bool operator<(const Record& other) const { return key() < other.key(); }
    bool operator==(const Record& other) const { return key() == other.key(); }
};

template<class T> T number(const uint8_t* data) { T value; std::memcpy(&value, data, sizeof(T)); return value; }
std::string quote(const std::string& value) {
    std::string result = "\"";
    for (unsigned char ch : value) {
        if (ch == '\\' || ch == '"') { result += '\\'; result += ch; }
        else if (ch == '\n') result += "\\n";
        else if (ch == '\r') result += "\\r";
        else if (ch >= 32) result += ch;
    }
    return result + '"';
}

struct Reader {
    int pid, fd, pointerSize;
    std::vector<Region> regions;
    Reader(int target) : pid(target), fd(-1), pointerSize(8) {
        std::ifstream maps("/proc/" + std::to_string(pid) + "/maps");
        if (!maps) throw std::runtime_error("无法读取游戏进程内存映射，请确认 ADB root 已生效。");
        std::string line;
        while (std::getline(maps, line)) {
            std::istringstream stream(line);
            std::string range, offset, device, inode;
            Region region;
            stream >> range >> region.permissions >> offset >> device >> inode;
            auto split = range.find('-');
            if (split == std::string::npos) continue;
            region.start = std::stoull(range.substr(0, split), nullptr, 16);
            region.end = std::stoull(range.substr(split + 1), nullptr, 16);
            region.offset = std::stoull(offset, nullptr, 16);
            std::getline(stream, region.path);
            auto first = region.path.find_first_not_of(' ');
            region.path = first == std::string::npos ? "" : region.path.substr(first);
            regions.push_back(region);
        }
        std::ifstream executable("/proc/" + std::to_string(pid) + "/exe", std::ios::binary);
        char header[5] = {};
        executable.read(header, 5);
        if (std::memcmp(header, "\177ELF", 4) != 0) throw std::runtime_error("无法识别游戏进程架构。");
        pointerSize = header[4] == 2 ? 8 : 4;
        fd = open(("/proc/" + std::to_string(pid) + "/mem").c_str(), O_RDONLY | O_CLOEXEC);
        if (fd < 0) throw std::runtime_error("Root 尚未允许读取游戏进程内存。");
    }
    ~Reader() { if (fd >= 0) close(fd); }
    U64 address(U64 value) const { return pointerSize == 8 ? value & 0x00ffffffffffffffULL : value; }
    size_t read(U64 location, void* target, size_t size) const {
        ssize_t result = pread64(fd, target, size, static_cast<off64_t>(address(location)));
        return result < 0 ? 0 : static_cast<size_t>(result);
    }
    U64 pointer(U64 location) const {
        U64 value = 0;
        if (read(location, &value, pointerSize) != static_cast<size_t>(pointerSize)) return 0;
        return address(value);
    }
    U64 integer(U64 location) const {
        U64 value = 0;
        return read(location, &value, 8) == 8 ? value : 0;
    }
    std::string text(U64 location) const {
        if (!location) return "";
        char data[160] = {};
        size_t count = read(location, data, sizeof(data) - 1);
        return std::string(data, strnlen(data, count));
    }
    std::string managedText(U64 location) const {
        int32_t count = 0;
        if (!location || read(location + 16, &count, 4) != 4 || count < 0 || count > 4096) return "";
        std::vector<uint16_t> chars(count);
        if (read(location + 20, chars.data(), count * 2) != static_cast<size_t>(count * 2)) return "";
        std::string result;
        for (auto ch : chars) { if (ch > 127) return ""; result += static_cast<char>(ch); }
        return result;
    }
    std::string byteHex(U64 location) const {
        U64 count = integer(location + 24);
        if (!location || !count || count > 1024) return "";
        std::vector<uint8_t> data(count);
        if (read(location + 32, data.data(), count) != count) return "";
        std::string result;
        const char* hex = "0123456789abcdef";
        for (auto ch : data) { result += hex[ch >> 4]; result += hex[ch & 15]; }
        return result;
    }
    template<class F> void scan(F action) const {
        constexpr size_t step = 8 * 1024 * 1024;
        std::vector<uint8_t> chunk(step + 128);
        for (const auto& region : regions) {
            if (region.permissions.size() < 4 || region.permissions[0] != 'r' ||
                region.permissions[1] != 'w' || region.permissions[3] != 'p') continue;
            // IL2CPP objects are native allocations, not Java ART allocations.
            // Avoid faulting Android's large, mostly reserved Dalvik arenas.
            if (region.path.find("dalvik") != std::string::npos || region.path.find("jit-") != std::string::npos ||
                region.path.rfind("/dev/", 0) == 0) continue;
            for (U64 current = region.start; current < region.end; current += step) {
                size_t size = static_cast<size_t>(std::min<U64>(chunk.size(), region.end - current));
                size_t got = read(current, chunk.data(), size);
                for (size_t pos = 0; pos + pointerSize <= got && pos < step; pos += pointerSize) {
                    U64 value = pointerSize == 8 ? number<U64>(chunk.data() + pos) : number<uint32_t>(chunk.data() + pos);
                    action(current + pos, address(value));
                }
            }
        }
    }
};

struct Metadata {
    std::vector<uint8_t> bytes;
    std::vector<Type> types;
    int version;
    U64 base;
    Metadata(const Reader& reader, const std::string& package) : version(0), base(0) {
        std::string path;
        for (const auto& region : reader.regions) {
            if (region.path.find("global-metadata.dat") != std::string::npos &&
                region.path.find(package) != std::string::npos && region.offset == 0) {
                path = region.path;
                base = region.start;
                break;
            }
        }
        if (!base) throw std::runtime_error("未找到当前游戏的 IL2CPP 元数据，请进入游戏后重试。");
        std::ifstream file(path, std::ios::binary | std::ios::ate);
        if (!file) throw std::runtime_error("无法读取游戏元数据文件。");
        auto size = file.tellg();
        if (size < 256 || size > 128 * 1024 * 1024) throw std::runtime_error("元数据文件大小异常。");
        bytes.resize(static_cast<size_t>(size));
        file.seekg(0); file.read(reinterpret_cast<char*>(bytes.data()), size);
        if (u32(0) != 0xfab11baf) throw std::runtime_error("不匹配的游戏元数据格式。");
        version = static_cast<int>(u32(4));
        if (version < 29 || version > 39) throw std::runtime_error("当前 Android 元数据版本尚未适配。");
        unsigned sectionSize = version >= 38 ? 12 : 8;
        auto section = [&](int index, int field) { return u32(8 + index * sectionSize + field * 4); };
        U64 strings = section(2, 0), stringSize = section(2, 1);
        U64 typeOffset = section(19, 0), typeBytes = section(19, 1);
        U64 stride;
        if (version >= 38) {
            U64 count = section(19, 2);
            if (!count || typeBytes % count) throw std::runtime_error("类型表格式异常。");
            stride = typeBytes / count;
        } else stride = version <= 31 ? 88 : 84;
        if (stride < 70 || stride > 100 || typeOffset + typeBytes > bytes.size() || strings + stringSize > bytes.size())
            throw std::runtime_error("客户端类型布局尚未匹配。");
        auto text = [&](U64 index) {
            if (index >= stringSize) return std::string();
            const char* data = reinterpret_cast<const char*>(bytes.data() + strings + index);
            return std::string(data, strnlen(data, static_cast<size_t>(std::min<U64>(stringSize - index, 200))));
        };
        for (U64 pos = typeOffset; pos + stride <= typeOffset + typeBytes; pos += stride) {
            auto name = text(u32(pos));
            if (name == "GachaHistoryDB") {
                U64 typeWidth = 4, genericWidth = 4;
                if (version >= 38) {
                    U64 parameters = section(10, 2);
                    if (!parameters) throw std::runtime_error("参数表格式异常。");
                    typeWidth = section(10, 1) / parameters - 8;
                    U64 genericCount = section(14, 2);
                    genericWidth = genericCount < 256 ? 1 : genericCount < 65536 ? 2 : 4;
                }
                U64 fieldStartOffset = 8 + 3 * typeWidth + (version <= 31 ? 4 : 0) + genericWidth + 4;
                U64 start = u32(pos + fieldStartOffset);
                U64 fieldCountOffset = pos + fieldStartOffset + 32 + 4;
                if (fieldCountOffset + 2 > bytes.size()) throw std::runtime_error("字段表异常。");
                uint16_t count = number<uint16_t>(bytes.data() + fieldCountOffset);
                const std::array<std::string, 5> expected = {"<RecruitedAt>k__BackingField", "<ShopRecruitId>k__BackingField",
                    "<RecruitCount>k__BackingField", "<SeqInBatch>k__BackingField", "<CharacterId>k__BackingField"};
                if (count != expected.size()) throw std::runtime_error("募集历史字段已变化，已停止读取。");
                U64 fieldWidth = 8 + typeWidth;
                for (size_t i = 0; i < expected.size(); i++) {
                    if (text(u32(section(11, 0) + (start + i) * fieldWidth)) != expected[i])
                        throw std::runtime_error("募集历史字段已变化，已停止读取。");
                }
            }
            if (name == "GachaHistoryDB" || name == "GachaInfoObject" || name == "AccountInfo" || name == "SessionKey" || name == "GameSessionManager")
                types.push_back({name, text(u32(pos + 4)), strings + u32(pos)});
        }
        for (const auto& wanted : {"GachaHistoryDB", "GachaInfoObject", "AccountInfo", "SessionKey"}) {
            bool found = false;
            for (const auto& type : types) if (type.name == wanted) found = true;
            if (!found) throw std::runtime_error("当前游戏版本未包含募集历史模型。");
        }
    }
    uint32_t u32(U64 offset) const {
        if (offset + 4 > bytes.size()) throw std::runtime_error("元数据表越界。");
        return number<uint32_t>(bytes.data() + offset);
    }
};

bool record(const Reader& reader, U64 pointer, const std::set<U64>& classes, Record& result) {
    if (!classes.count(reader.pointer(pointer))) return false;
    std::array<uint8_t, 48> data{};
    const int header = reader.pointerSize * 2;
    if (reader.read(pointer, data.data(), header + 32) != static_cast<size_t>(header + 32)) return false;
    result.ticks = number<U64>(data.data() + header);
    result.shop = number<U64>(data.data() + header + 8);
    result.count = number<int32_t>(data.data() + header + 16);
    result.sequence = number<int32_t>(data.data() + header + 20);
    result.character = number<U64>(data.data() + header + 24);
    auto ticks = result.ticks & ((1ULL << 62) - 1);
    return ticks >= 637134336000000000ULL && ticks <= 640605888000000000ULL &&
        result.shop > 0 && result.shop < 1000000000 && result.character >= 10000 && result.character < 30000 &&
        (result.count == 1 || result.count == 10) && result.sequence >= 0 && result.sequence < result.count;
}

bool history(const Reader& reader, U64 list, const std::set<U64>& classes, std::vector<Record>& result) {
    const int p = reader.pointerSize;
    if (!list) return false;
    U64 array = reader.pointer(list + 2 * p);
    int32_t count = 0;
    if (!array || reader.read(list + 3 * p, &count, 4) != 4 || count <= 0 || count > 100000) return false;
    U64 capacity = reader.pointer(array + 3 * p);
    if (capacity < static_cast<U64>(count) || capacity > 200000) return false;
    result.clear(); result.reserve(count);
    for (int i = 0; i < count; i++) {
        Record item;
        if (!record(reader, reader.pointer(array + 4 * p + i * p), classes, item)) return false;
        result.push_back(item);
    }
    int32_t after = 0;
    if (reader.read(list + 3 * p, &after, 4) != 4 || after != count) return false;
    std::sort(result.begin(), result.end());
    return true;
}

int main(int argc, char** argv) {
    try {
        if (argc != 4 && argc != 5) throw std::runtime_error("读取参数不完整。");
        bool sessionOnly = argc == 5 && std::string(argv[4]) == "--session";
        if (argc == 5 && !sessionOnly) throw std::runtime_error("读取模式无效。");
        alarm(75);
        int pid = std::stoi(argv[1]);
        std::string package = argv[2], expectedAccount = argv[3];
        if (pid <= 1 || package.find('/') != std::string::npos) throw std::runtime_error("游戏进程参数无效。");
        Reader reader(pid);
        Metadata meta(reader, package);
        std::map<std::string, std::set<U64>> classes;
        reader.scan([&](U64 location, U64 value) {
            for (const auto& type : meta.types) {
                if (value != meta.base + type.nameOffset || location < 2 * reader.pointerSize) continue;
                auto address = location - 2 * reader.pointerSize;
                if (reader.text(reader.pointer(address + 3 * reader.pointerSize)) == type.space)
                    classes[type.name].insert(address);
            }
        });
        if (sessionOnly) {
            if (reader.pointerSize != 8) throw std::runtime_error("登录态初始化需要 64 位游戏。");
            std::set<std::pair<std::string,std::string>> sessions;
            using Crypto = std::tuple<std::string,std::string,std::string,std::string,std::string>;
            std::set<Crypto> cryptos;
            reader.scan([&](U64 location,U64 value) {
                if (classes["AccountInfo"].count(value)) {
                    U64 id=reader.integer(location+16), session=reader.pointer(location+24);
                    if (!id || id>=1000000000000000000ULL || !classes["SessionKey"].count(reader.pointer(session)) || reader.integer(session+16)!=id) return;
                    auto token=reader.managedText(reader.pointer(session+24));
                    auto account=std::to_string(id);
                    if (token.size()>=20 && token.size()<=4096 && (expectedAccount=="0" || expectedAccount==account)) sessions.insert({account,token});
                }
                if (classes["GameSessionManager"].count(value)) {
                    if (reader.managedText(reader.pointer(location+0x98))!="https://prod-game.bluearchiveyostar.com:5000/api/") return;
                    if (reader.managedText(reader.pointer(location+0xa0))!="https://prod-gateway.bluearchiveyostar.com:5100/api/") return;
                    U64 holder=reader.pointer(location+0x58);
                    auto a=reader.byteHex(reader.pointer(holder+0x10)), b=reader.byteHex(reader.pointer(holder+0x18)), c=reader.byteHex(reader.pointer(holder+0x20));
                    auto iv=reader.byteHex(reader.pointer(location+0x60)), key=reader.byteHex(reader.pointer(location+0x68)), encryptedIV=reader.byteHex(reader.pointer(location+0x70));
                    if (a.size()!=10 || b.size()!=10 || c.size()!=12 || iv.size()!=32 || key.size()!=64 || encryptedIV.size()!=64) return;
                    cryptos.insert({a+b+c,iv,key,encryptedIV,reader.managedText(reader.pointer(location+0x50))});
                }
            });
            std::set<std::string> ids;
            for (const auto& item:sessions) ids.insert(item.first);
            if (ids.size()!=1 || cryptos.empty() || sessions.size()*cryptos.size()>16) throw std::runtime_error("未找到当前游戏的有效登录态，请进入主界面后重试。");
            std::cout<<"{\"ok\":true,\"candidates\":[";
            bool first=true;
            for (const auto& item:sessions) for (const auto& crypto:cryptos) {
                if (!first) std::cout<<','; first=false;
                std::cout<<"{\"account_id\":"<<quote(item.first)<<",\"token\":"<<quote(item.second)
                    <<",\"key\":"<<quote(std::get<0>(crypto))<<",\"iv\":"<<quote(std::get<1>(crypto))
                    <<",\"encrypted_key\":"<<quote(std::get<2>(crypto))<<",\"encrypted_iv\":"<<quote(std::get<3>(crypto))
                    <<",\"bundle_version\":"<<quote(std::get<4>(crypto))<<'}';
            }
            std::cout<<"]}"<<std::endl;
            return 0;
        }
        if (classes["GachaHistoryDB"].empty() || classes["GachaInfoObject"].empty())
            throw std::runtime_error("募集历史尚未加载，请在游戏中点开募集记录后更新。");
        std::set<std::vector<Record>> caches;
        std::set<std::string> accounts;
        reader.scan([&](U64 location, U64 value) {
            int p = reader.pointerSize;
            if (classes["AccountInfo"].count(value)) {
                U64 id = reader.integer(location + 2 * p);
                U64 session = reader.pointer(location + 2 * p + 8);
                if (id > 0 && id < 1000000000000000000ULL && classes["SessionKey"].count(reader.pointer(session)) &&
                    reader.integer(session + 2 * p) == id) accounts.insert(std::to_string(id));
            }
            if (classes["GachaInfoObject"].count(value)) {
                // Validate element classes for each candidate field, so platform
                // base-class padding does not turn a neighboring list into data.
                for (int offset = 2 * p; offset <= 12 * p; offset += p) {
                    uint8_t dirty = 1;
                    if (reader.read(location + offset + p, &dirty, 1) != 1 || dirty) continue;
                    std::vector<Record> items;
                    if (history(reader, reader.pointer(location + offset), classes["GachaHistoryDB"], items))
                        caches.insert(std::move(items));
                }
            }
        });
        if (caches.empty()) throw std::runtime_error("没有已加载的募集明细，请先在游戏中打开募集记录。");
        if (caches.size() != 1) throw std::runtime_error("存在多份募集缓存，请重新进入游戏并打开募集记录。");
        std::string account;
        if (accounts.count(expectedAccount)) account = expectedAccount;
        else if (accounts.size() == 1) account = *accounts.begin();
        else throw std::runtime_error("无法唯一识别当前游戏账号。");
        const auto& records = *caches.begin();
        std::cout << "{\"ok\":true,\"account_id\":" << quote(account)
                  << ",\"metadata_version\":" << meta.version << ",\"pointer_size\":" << reader.pointerSize
                  << ",\"loaded_count\":" << records.size() << ",\"records\":[";
        bool first = true;
        for (const auto& item : records) {
            if (!first) std::cout << ',';
            first = false;
            std::cout << "{\"RecruitedAtTicks\":" << item.ticks << ",\"ShopRecruitId\":" << item.shop
                      << ",\"RecruitCount\":" << item.count << ",\"SeqInBatch\":" << item.sequence
                      << ",\"CharacterId\":" << item.character << '}';
        }
        std::cout << "]}" << std::endl;
        return 0;
    } catch (const std::exception& error) {
        std::cout << "{\"ok\":false,\"message\":" << quote(error.what()) << "}" << std::endl;
        return 2;
    }
}
