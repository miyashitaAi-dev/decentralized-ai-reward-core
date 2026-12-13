import { useState, useEffect } from "react";
import { ethers } from "ethers";

export default function DecentralizedAIPlatform() {
  const [taskList, setTaskList] = useState([]);
  const [task, setTask] = useState({ title: "", description: "", reward: "" });
  const [account, setAccount] = useState("");
  const [provider, setProvider] = useState(null);

  const TOKEN_ADDRESS = "0xYourTokenAddressHere";
  const TOKEN_ABI = [
    "function transfer(address to, uint amount) external returns (bool)",
    "function balanceOf(address owner) view returns (uint)"
  ];

  useEffect(() => {
    if (window.ethereum) {
      const ethProvider = new ethers.BrowserProvider(window.ethereum);
      setProvider(ethProvider);
    }
  }, []);

  const connectWallet = async () => {
    const signer = await provider.getSigner();
    const address = await signer.getAddress();
    setAccount(address);
  };

  const handleTaskSubmit = () => {
    if (task.title && task.description) {
      setTaskList([...taskList, task]);
      setTask({ title: "", description: "", reward: "" });
    }
  };

  const handleRewardDistribution = async (index) => {
    const signer = await provider.getSigner();
    const token = new ethers.Contract(TOKEN_ADDRESS, TOKEN_ABI, signer);
    try {
      const reward = ethers.parseUnits(taskList[index].reward, 18);
      const tx = await token.transfer(account, reward);
      await tx.wait();
      alert("報酬送信完了");
    } catch (err) {
      console.error(err);
      alert("送信失敗");
    }
  };

  return (
    <div style={{ padding: 20 }}>
      <h2>🧠 分散AI報酬タスク</h2>
      {!account && <button onClick={connectWallet}>ウォレット接続</button>}
      <div>
        <input placeholder="タイトル" value={task.title} onChange={(e) => setTask({ ...task, title: e.target.value })} />
        <textarea placeholder="説明" value={task.description} onChange={(e) => setTask({ ...task, description: e.target.value })}></textarea>
        <input placeholder="報酬（例: 0.01）" value={task.reward} onChange={(e) => setTask({ ...task, reward: e.target.value })} />
        <button onClick={handleTaskSubmit}>出題</button>
      </div>
      {taskList.map((t, i) => (
        <div key={i} style={{ border: "1px solid gray", margin: 10, padding: 10 }}>
          <h4>{t.title}</h4>
          <p>{t.description}</p>
          <p>報酬: {t.reward}</p>
          <button onClick={() => handleRewardDistribution(i)}>報酬分配</button>
        </div>
      ))}
    </div>
  );
}
